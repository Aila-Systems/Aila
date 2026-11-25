mod elf;
mod io;
mod net;
mod runtime;

use super::{CALL_DEPTH, Instruction, MEMORY_WORDS, Op, Program};
use runtime::Runtime;

const SYSCALL: &[u8] = &[0x0f, 0x05];
const RET: &[u8] = &[0xc3];
const EQUAL: u8 = 0x84;
const NOT_EQUAL: u8 = 0x85;
const ABOVE_OR_EQUAL: u8 = 0x83;

pub(super) fn compile(program: &Program) -> Result<Vec<u8>, String> {
    let mut machine = Machine::default();
    let runtime = Runtime::allocate(&mut machine);
    let entries: Vec<_> = program.0.iter().map(|_| machine.label()).collect();
    runtime.emit(&mut machine, entries[0]);

    for (index, instruction) in program.0.iter().enumerate() {
        machine.bind(entries[index]);
        emit_instruction(&mut machine, &runtime, &entries, instruction);
    }
    machine.jump(runtime.fell_off);
    elf::executable(&machine.finish())
}

fn emit_instruction(
    code: &mut Machine,
    runtime: &Runtime,
    entries: &[Label],
    instruction: &Instruction,
) {
    use Op::*;

    let [a, b, c] = instruction.args;
    match instruction.op {
        Halt => code.jump(runtime.halt),
        Fail => code.jump(runtime.fail),
        Lit => {
            code.imm32(0xb8, b); // mov eax, immediate (zero extends to rax)
            code.store(a);
        }
        Mov => {
            code.load(0, b);
            code.store(a);
        }
        Add | Sub | Mul | Div | Rem | Eq | Lt => {
            code.load(0, b);
            code.load(1, c);
            emit_binary(code, runtime, instruction.op);
            code.store(a);
        }
        Jmp => code.jump(entries[a as usize]),
        Jz => {
            code.load(0, a);
            code.bytes(&[0x48, 0x85, 0xc0]); // test rax, rax
            code.branch(EQUAL, entries[b as usize]);
        }
        Call | Apply => emit_call(code, runtime, entries[a as usize], instruction.op == Apply),
        Ret => {
            code.bytes(&[0x45, 0x85, 0xed]); // test r13d, r13d
            code.branch(EQUAL, runtime.empty_stack);
            code.bytes(RET);
        }
        Read => {
            code.call(runtime.read);
            code.store(a);
        }
        Write => {
            code.load(0, a);
            code.call(runtime.write);
        }
        Diagnostic => {
            code.load(0, a);
            code.call(runtime.diagnostic);
        }
        Argument => {
            code.load(0, b);
            code.load(1, c);
            code.call(runtime.argument);
            code.store(a);
        }
        Io => {
            code.load(0, b);
            code.load(1, c);
            code.call(runtime.io);
            code.store(a);
        }
        InputFile | OutputFile => {
            code.load(0, a);
            code.call(if instruction.op == InputFile {
                runtime.input_file
            } else {
                runtime.output_file
            });
        }
        Load | Store => {
            let load = instruction.op == Load;
            code.load(0, if load { b } else { a });
            code.imm32_64(&[0x48, 0x3d], MEMORY_WORDS as u32); // cmp rax, memory size
            code.branch(ABOVE_OR_EQUAL, runtime.bad_address);
            if load {
                code.bytes(&[0x48, 0x8b, 0x04, 0xc3]); // mov rax, [rbx + rax*8]
                code.store(a);
            } else {
                code.load(1, b);
                code.bytes(&[0x48, 0x89, 0x0c, 0xc3]); // mov [rbx + rax*8], rcx
            }
        }
    }
}

fn emit_binary(code: &mut Machine, runtime: &Runtime, op: Op) {
    match op {
        Op::Add => code.bytes(&[0x48, 0x01, 0xc8]), // add rax, rcx
        Op::Sub => code.bytes(&[0x48, 0x29, 0xc8]), // sub rax, rcx
        Op::Mul => code.bytes(&[0x48, 0x0f, 0xaf, 0xc1]), // imul rax, rcx
        Op::Eq | Op::Lt => {
            code.bytes(&[0x48, 0x39, 0xc8]); // cmp rax, rcx
            code.bytes(&[0x0f, if op == Op::Eq { 0x94 } else { 0x9c }, 0xc0]); // sete/setl al
            code.bytes(&[0x0f, 0xb6, 0xc0]); // movzx eax, al
        }
        Op::Div | Op::Rem => {
            let error = if op == Op::Div {
                runtime.bad_division
            } else {
                runtime.bad_remainder
            };
            code.bytes(&[0x48, 0x85, 0xc9]); // test rcx, rcx
            code.branch(EQUAL, error);
            code.bytes(&[0x48, 0x83, 0xf9, 0xff]); // cmp rcx, -1
            let divide = code.label();
            code.branch(NOT_EQUAL, divide);
            code.bytes(&[0x48, 0xba]); // mov rdx, i64::MIN
            code.bytes(&i64::MIN.to_le_bytes());
            code.bytes(&[0x48, 0x39, 0xd0]); // cmp rax, rdx
            code.branch(EQUAL, error);
            code.bind(divide);
            code.bytes(&[0x48, 0x99, 0x48, 0xf7, 0xf9]); // cqo; idiv rcx
            if op == Op::Rem {
                code.bytes(&[0x48, 0x89, 0xd0]);
            } // mov rax, rdx
        }
        _ => unreachable!("expected binary operation"),
    }
}

fn emit_call(code: &mut Machine, runtime: &Runtime, target: Label, framed: bool) {
    const SNAPSHOT_SIZE: u32 = ((super::REGISTERS - 1) * 8) as u32;
    const SAVED_REGISTERS: u32 = (super::REGISTERS - 1) as u32;

    code.imm32_64(&[0x41, 0x81, 0xfd], CALL_DEPTH as u32); // cmp r13d, call depth limit
    code.branch(ABOVE_OR_EQUAL, runtime.deep_stack);
    code.bytes(&[0x41, 0xff, 0xc5]); // inc r13d
    if framed {
        code.imm32_64(&[0x48, 0x81, 0xec], SNAPSHOT_SIZE); // sub rsp, snapshot size
        code.bytes(&[0x49, 0x8d, 0x74, 0x24, 8]); // lea rsi, [r12 + 8]
        code.bytes(&[0x48, 0x89, 0xe7]); // mov rdi, rsp
        code.imm32(0xb9, SAVED_REGISTERS); // mov ecx, register count
        code.bytes(&[0xf3, 0x48, 0xa5]); // rep movsq
    }
    code.call(target);
    if framed {
        code.bytes(&[0x48, 0x89, 0xe6]); // mov rsi, rsp
        code.bytes(&[0x49, 0x8d, 0x7c, 0x24, 8]); // lea rdi, [r12 + 8]
        code.imm32(0xb9, SAVED_REGISTERS);
        code.bytes(&[0xf3, 0x48, 0xa5]); // rep movsq
        code.imm32_64(&[0x48, 0x81, 0xc4], SNAPSHOT_SIZE); // add rsp, snapshot size
    }
    code.bytes(&[0x41, 0xff, 0xcd]); // dec r13d
}

#[derive(Clone, Copy)]
struct Label(usize);

#[derive(Default)]
struct Machine {
    code: Vec<u8>,
    labels: Vec<Option<usize>>,
    fixups: Vec<(usize, Label)>,
}

impl Machine {
    fn label(&mut self) -> Label {
        let label = Label(self.labels.len());
        self.labels.push(None);
        label
    }

    fn bind(&mut self, label: Label) {
        assert!(self.labels[label.0].replace(self.code.len()).is_none());
    }

    fn bytes(&mut self, bytes: &[u8]) {
        self.code.extend_from_slice(bytes);
    }

    fn imm32(&mut self, opcode: u8, value: u32) {
        self.imm32_64(&[opcode], value);
    }

    fn imm32_64(&mut self, opcode: &[u8], value: u32) {
        self.bytes(opcode);
        self.bytes(&value.to_le_bytes());
    }

    fn relative(&mut self, opcode: &[u8], target: Label) {
        self.bytes(opcode);
        self.fixups.push((self.code.len(), target));
        self.bytes(&[0; 4]);
    }

    fn jump(&mut self, target: Label) {
        self.relative(&[0xe9], target);
    }
    fn call(&mut self, target: Label) {
        self.relative(&[0xe8], target);
    }
    fn branch(&mut self, condition: u8, target: Label) {
        self.relative(&[0x0f, condition], target);
    }

    fn load(&mut self, cpu_register: u8, core_register: u32) {
        self.imm32_64(
            &[0x49, 0x8b, 0x84 | cpu_register << 3, 0x24],
            core_register * 8,
        );
    }

    fn store(&mut self, core_register: u32) {
        self.imm32_64(&[0x49, 0x89, 0x84, 0x24], core_register * 8); // mov [r12 + core register offset], rax
    }

    fn finish(mut self) -> Vec<u8> {
        for (offset, label) in self.fixups {
            let target = self.labels[label.0].expect("unbound machine-code label");
            let displacement =
                i32::try_from(target as i64 - (offset + 4) as i64).expect("oversized native image");
            self.code[offset..offset + 4].copy_from_slice(&displacement.to_le_bytes());
        }
        self.code
    }
}
