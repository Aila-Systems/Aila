use super::elf::{CORE_MEMORY, DATA_BASE, PAGE, STACK_TOP};
use super::{ABOVE_OR_EQUAL, EQUAL, Label, Machine, NOT_EQUAL, RET, SYSCALL};

const SYS_READ: u32 = 0;
const SYS_WRITE: u32 = 1;
const SYS_OPEN: u32 = 2;
const SYS_CLOSE: u32 = 3;
const SYS_BRK: u32 = 12;
const SYS_EXIT: u32 = 60;
const INPUT_BYTE: u32 = (super::super::REGISTERS * 8) as u32;
const INITIAL_STACK: u32 = INPUT_BYTE + 8;
const INPUT_DESCRIPTOR: u32 = INITIAL_STACK + 8;
const INPUT_PATH: u32 = DATA_BASE + PAGE as u32;
const OUTPUT_PATH: u32 = INPUT_PATH + PAGE as u32;
const SIGN: u8 = 0x88;
const LESS_OR_EQUAL: u8 = 0x8e;
const ABOVE: u8 = 0x87;
const BELOW_OR_EQUAL: u8 = 0x86;

pub(super) struct Runtime {
    pub halt: Label,
    pub fail: Label,
    pub read: Label,
    pub write: Label,
    pub empty_stack: Label,
    pub deep_stack: Label,
    pub bad_address: Label,
    pub bad_division: Label,
    pub bad_remainder: Label,
    pub fell_off: Label,
    pub diagnostic: Label,
    pub argument: Label,
    pub input_file: Label,
    pub output_file: Label,
    pub io: Label,
}

impl Runtime {
    pub fn allocate(code: &mut Machine) -> Self {
        Self {
            halt: code.label(),
            fail: code.label(),
            read: code.label(),
            write: code.label(),
            empty_stack: code.label(),
            deep_stack: code.label(),
            bad_address: code.label(),
            bad_division: code.label(),
            bad_remainder: code.label(),
            fell_off: code.label(),
            diagnostic: code.label(),
            argument: code.label(),
            input_file: code.label(),
            output_file: code.label(),
            io: code.label(),
        }
    }

    pub fn emit(&self, code: &mut Machine, first_instruction: Label) {
        let input_error = code.label();
        let output_error = code.label();
        let invalid_byte = code.label();
        let allocation_error = code.label();
        let write_all = code.label();
        let report = code.label();
        let bad_path = code.label();
        let open_error = code.label();
        let open_file = code.label();
        let copy_path = code.label();
        entry(code, first_instruction);
        read_byte(code, self.read, input_error);
        append_byte(code, self.write, invalid_byte, allocation_error);
        flush_and_exit(
            code,
            self.halt,
            write_all,
            output_error,
            open_file,
            open_error,
        );
        emit_write_all(code, write_all);
        write_diagnostic(code, self.diagnostic, write_all, invalid_byte);
        copy_argument(code, self.argument, self.bad_address);
        copy_file_path(code, copy_path, self.bad_address, invalid_byte, bad_path);
        select_input_file(code, self.input_file, copy_path, open_file, open_error);
        code.bind(self.output_file);
        code.imm32(0xbf, OUTPUT_PATH);
        code.jump(copy_path);
        code.bind(open_file);
        syscall(code, SYS_OPEN);
        code.bytes(&[0x83, 0xf8, 0xfc]); // cmp eax, -EINTR
        code.branch(EQUAL, open_file);
        code.bytes(RET);

        super::io::emit(code, self.io);

        code.bind(report);
        code.imm32(0xbf, 2); // mov edi, stderr
        code.call(write_all);
        exit(code, 2);

        for (label, message) in [
            (self.fail, "program rejected its input (fail)\n"),
            (self.empty_stack, "return with an empty call stack\n"),
            (self.deep_stack, "call stack overflow\n"),
            (self.bad_address, "memory address out of range\n"),
            (self.bad_division, "division by zero or overflow\n"),
            (self.bad_remainder, "remainder by zero or overflow\n"),
            (self.fell_off, "execution reached the end without halt\n"),
            (invalid_byte, "write expects a byte in 0..256\n"),
            (allocation_error, "cannot grow stdout buffer\n"),
            (input_error, "cannot read stdin\n"),
            (output_error, "cannot write stdout\n"),
            (bad_path, "empty file path or path too long\n"),
            (open_error, "cannot open file\n"),
        ] {
            error_message(code, label, report, message);
        }
    }
}

fn write_diagnostic(code: &mut Machine, start: Label, write_all: Label, invalid_byte: Label) {
    code.bind(start);
    code.imm32_64(&[0x48, 0x3d], 255); // cmp rax, 255
    code.branch(ABOVE, invalid_byte);
    code.bytes(&[0x41, 0x88, 0x84, 0x24]); // mov [r12 + input scratch], al
    code.bytes(&INPUT_BYTE.to_le_bytes());
    code.imm32(0xbe, DATA_BASE + INPUT_BYTE);
    code.imm32(0xbf, 2);
    code.imm32(0xba, 1);
    code.call(write_all);
    code.bytes(&[0x85, 0xc0]); // test eax, eax
    let done = code.label();
    code.branch(EQUAL, done);
    exit(code, 2);
    code.bind(done);
    code.bytes(RET);
}

// r12 addresses the Core registers, rbx addresses the Core memory, r13d
// counts Core calls. r14, r15 and r8 are the stdout base, cursor and limit.
fn entry(code: &mut Machine, first_instruction: Label) {
    code.imm32_64(&[0x41, 0xbc], DATA_BASE); // mov r12d, Core registers
    code.imm32(0xbb, CORE_MEMORY); // mov ebx, Core memory
    code.imm32_64(&[0x49, 0x89, 0xa4, 0x24], INITIAL_STACK); // mov [r12 + original stack], rsp
    code.imm32(0xbc, STACK_TOP); // mov esp, native stack top
    code.bytes(&[0x45, 0x31, 0xed, 0xfc]); // xor r13d, r13d; cld
    code.bytes(&[0x31, 0xff]); // xor edi, edi
    syscall(code, SYS_BRK);
    code.bytes(&[0x49, 0x89, 0xc6]); // mov r14, rax
    code.bytes(&[0x49, 0x89, 0xc7]); // mov r15, rax
    code.bytes(&[0x49, 0x89, 0xc0]); // mov r8, rax
    code.jump(first_instruction);
}

fn read_byte(code: &mut Machine, start: Label, error: Label) {
    let retry = code.label();
    let eof = code.label();
    code.bind(start);
    code.imm32_64(&[0x49, 0x8b, 0xbc, 0x24], INPUT_DESCRIPTOR); // mov rdi, input fd (initially stdin)
    code.imm32(0xbe, DATA_BASE + INPUT_BYTE); // mov esi, input byte address
    code.imm32(0xba, 1); // mov edx, 1
    code.bind(retry);
    syscall(code, SYS_READ);
    code.bytes(&[0x83, 0xf8, 0xfc]); // cmp eax, -EINTR
    code.branch(EQUAL, retry);
    code.bytes(&[0x48, 0x85, 0xc0]); // test rax, rax
    code.branch(SIGN, error);
    code.branch(EQUAL, eof);
    code.imm32_64(&[0x41, 0x0f, 0xb6, 0x84, 0x24], INPUT_BYTE); // movzx eax, byte [r12 + input offset]
    code.bytes(RET);
    code.bind(eof);
    code.bytes(&[0x48, 0x83, 0xc8, 0xff]); // or rax, -1
    code.bytes(RET);
}

fn append_byte(code: &mut Machine, start: Label, invalid_byte: Label, allocation_error: Label) {
    let store = code.label();
    code.bind(start);
    code.imm32_64(&[0x48, 0x3d], 255); // cmp rax, 255
    code.branch(ABOVE, invalid_byte);
    code.bytes(&[0x4d, 0x39, 0xc7]); // cmp r15, r8
    code.branch(NOT_EQUAL, store);
    code.bytes(&[0x89, 0xc2]); // mov edx, eax (save the byte across brk)
    code.imm32_64(&[0x49, 0x8d, 0xb8], PAGE as u32); // lea rdi, [r8 + page size]
    syscall(code, SYS_BRK);
    code.bytes(&[0x48, 0x39, 0xf8]); // cmp rax, rdi
    code.branch(NOT_EQUAL, allocation_error);
    code.bytes(&[0x49, 0x89, 0xc0, 0x89, 0xd0]); // mov r8, rax; mov eax, edx
    code.bind(store);
    code.bytes(&[0x41, 0x88, 0x07, 0x49, 0xff, 0xc7]); // mov [r15], al; inc r15
    code.bytes(RET);
}

fn flush_and_exit(
    code: &mut Machine,
    start: Label,
    write_all: Label,
    error: Label,
    open: Label,
    open_error: Label,
) {
    let stdout = code.label();
    let flush = code.label();
    code.bind(start);
    code.imm32(0xbf, OUTPUT_PATH); // mov edi, output path
    code.bytes(&[0x80, 0x3f, 0]); // cmp byte [rdi], 0
    code.branch(EQUAL, stdout);
    code.imm32(0xbe, 0x241); // O_WRONLY | O_CREAT | O_TRUNC
    code.imm32(0xba, 0o755);
    code.call(open);
    code.bytes(&[0x48, 0x85, 0xc0]); // test rax, rax
    code.branch(SIGN, open_error);
    code.bytes(&[0x48, 0x89, 0xc7]); // mov rdi, rax
    code.jump(flush);
    code.bind(stdout);
    code.imm32(0xbf, 1); // mov edi, stdout
    code.bind(flush);
    code.bytes(&[0x4c, 0x89, 0xf6]); // mov rsi, r14
    code.bytes(&[0x4c, 0x89, 0xfa, 0x4c, 0x29, 0xf2]); // mov rdx, r15; sub rdx, r14
    code.call(write_all);
    code.bytes(&[0x85, 0xc0]); // test eax, eax
    code.branch(NOT_EQUAL, error);
    exit(code, 0);
}

// rax: argv index, rcx: Core address. Return the byte count excluding NUL.
fn copy_argument(code: &mut Machine, start: Label, bad_address: Label) {
    let missing = code.label();
    let next = code.label();
    let done = code.label();
    code.bind(start);
    code.imm32_64(&[0x49, 0x8b, 0x94, 0x24], INITIAL_STACK); // mov rdx, original stack
    code.bytes(&[0x48, 0x3b, 0x02]); // cmp rax, [rdx] (argc)
    code.branch(ABOVE_OR_EQUAL, missing);
    code.bytes(&[0x48, 0x8b, 0x74, 0xc2, 8]); // mov rsi, [rdx + 8*rax + 8]
    code.bytes(&[0x31, 0xc0]); // xor eax, eax
    code.bind(next);
    code.imm32_64(&[0x48, 0x81, 0xf9], super::MEMORY_WORDS as u32); // cmp rcx, memory size
    code.branch(ABOVE_OR_EQUAL, bad_address);
    code.bytes(&[0x0f, 0xb6, 0x16]); // movzx edx, byte [rsi]
    code.bytes(&[0x48, 0x89, 0x14, 0xcb]); // mov [rbx + 8*rcx], rdx
    code.bytes(&[0x85, 0xd2]); // test edx, edx
    code.branch(EQUAL, done);
    code.bytes(&[0x48, 0xff, 0xc6, 0x48, 0xff, 0xc1, 0x48, 0xff, 0xc0]); // inc rsi, rcx, rax
    code.jump(next);
    code.bind(missing);
    code.bytes(&[0x48, 0x83, 0xc8, 0xff]); // or rax, -1
    code.bind(done);
    code.bytes(RET);
}

// rax: Core address, rdi: destination in native memory.
fn copy_file_path(
    code: &mut Machine,
    start: Label,
    bad_address: Label,
    invalid_byte: Label,
    bad_path: Label,
) {
    let next = code.label();
    let done = code.label();
    code.bind(start);
    code.imm32(0xba, PAGE as u32);
    code.bind(next);
    code.imm32_64(&[0x48, 0x3d], super::MEMORY_WORDS as u32); // cmp rax, memory size
    code.branch(ABOVE_OR_EQUAL, bad_address);
    code.bytes(&[0x48, 0x8b, 0x0c, 0xc3]); // mov rcx, [rbx + 8*rax]
    code.imm32_64(&[0x48, 0x81, 0xf9], 255);
    code.branch(ABOVE, invalid_byte);
    code.bytes(&[0x88, 0x0f]); // mov [rdi], cl
    code.bytes(&[0x85, 0xc9]); // test ecx, ecx
    code.branch(EQUAL, done);
    code.bytes(&[0x48, 0xff, 0xc0, 0x48, 0xff, 0xc7, 0xff, 0xca]); // inc rax, rdi; dec edx
    code.branch(NOT_EQUAL, next);
    code.jump(bad_path);
    code.bind(done);
    code.imm32_64(&[0x81, 0xfa], PAGE as u32); // cmp edx, page size (empty path)
    code.branch(EQUAL, bad_path);
    code.bytes(RET);
}

fn select_input_file(
    code: &mut Machine,
    start: Label,
    copy_path: Label,
    open: Label,
    open_error: Label,
) {
    let ready = code.label();
    code.bind(start);
    code.imm32(0xbf, INPUT_PATH);
    code.call(copy_path);
    code.imm32(0xbf, INPUT_PATH);
    code.bytes(&[0x31, 0xf6, 0x31, 0xd2]); // xor esi, esi; xor edx, edx
    code.call(open);
    code.bytes(&[0x48, 0x85, 0xc0]); // test rax, rax
    code.branch(SIGN, open_error);
    code.bytes(&[0x49, 0x89, 0xc1]); // mov r9, rax
    code.imm32_64(&[0x49, 0x8b, 0xbc, 0x24], INPUT_DESCRIPTOR);
    code.bytes(&[0x83, 0xff, 2]); // cmp edi, 2
    code.branch(BELOW_OR_EQUAL, ready);
    syscall(code, SYS_CLOSE);
    code.bind(ready);
    code.imm32_64(&[0x4d, 0x89, 0x8c, 0x24], INPUT_DESCRIPTOR); // mov [r12 + input fd], r9
    code.bytes(RET);
}

// rdi = target descriptor, rsi = bytes, rdx = remaining length. Return
// zero after the full buffer has been written and one on an I/O error.
fn emit_write_all(code: &mut Machine, start: Label) {
    let done = code.label();
    let error = code.label();
    code.bind(start);
    code.bytes(&[0x48, 0x85, 0xd2]); // test rdx, rdx
    code.branch(EQUAL, done);
    syscall(code, SYS_WRITE);
    code.bytes(&[0x83, 0xf8, 0xfc]); // cmp eax, -EINTR
    code.branch(EQUAL, start);
    code.bytes(&[0x48, 0x85, 0xc0]); // test rax, rax
    code.branch(LESS_OR_EQUAL, error);
    code.bytes(&[0x48, 0x01, 0xc6, 0x48, 0x29, 0xc2]); // add rsi, rax; sub rdx, rax
    code.jump(start);
    code.bind(done);
    code.bytes(&[0x31, 0xc0]); // xor eax, eax
    code.bytes(RET);
    code.bind(error);
    code.imm32(0xb8, 1);
    code.bytes(RET);
}

fn error_message(code: &mut Machine, label: Label, report: Label, message: &str) {
    let data = code.label();
    code.bind(label);
    code.relative(&[0x48, 0x8d, 0x35], data); // lea rsi, [rip + message]
    code.imm32(0xba, message.len() as u32); // mov edx, message length
    code.jump(report);
    code.bind(data);
    code.bytes(message.as_bytes());
}

fn syscall(code: &mut Machine, number: u32) {
    code.imm32(0xb8, number); // mov eax, syscall number
    code.bytes(SYSCALL);
}

fn exit(code: &mut Machine, status: u32) {
    code.imm32(0xbf, status); // mov edi, exit status
    syscall(code, SYS_EXIT);
    code.bytes(&[0x0f, 0x0b]); // ud2 if exit unexpectedly returns
}
