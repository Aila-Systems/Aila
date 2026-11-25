use super::elf::{DATA_BASE, PAGE};
use super::{ABOVE_OR_EQUAL, EQUAL, Label, MEMORY_WORDS, Machine, NOT_EQUAL, RET, SYSCALL};

const PATH_A: u32 = DATA_BASE + 3 * PAGE as u32;
const PATH_B: u32 = DATA_BASE + 4 * PAGE as u32;
const BUFFER: u32 = DATA_BASE + 5 * PAGE as u32;
const MEMORY_LIMIT: u32 = MEMORY_WORDS as u32;
const BLOCK: u32 = PAGE as u32;
const ABOVE: u8 = 0x87;
const SIGN: u8 = 0x88;
const OPEN_READ: u32 = 0xa0000; // O_CLOEXEC | O_NOFOLLOW
const OPEN_APPEND: u32 = OPEN_READ | 0x441; // O_APPEND | O_CREAT | O_WRONLY
const OPEN_CREATE: u32 = OPEN_READ | 0xc1; // O_EXCL | O_CREAT | O_WRONLY
const OPEN_DIRECTORY: u32 = OPEN_READ | 0x10000; // O_DIRECTORY

// Same runtime as fileIoRuntime() in bootstrap/aot.ail. The Core register
// file, memory base, call depth and stdout registers remain live on entry.
pub(super) fn emit(code: &mut Machine, start: Label) {
    let invalid = code.label();
    let done = code.label();
    let open_read = code.label();
    let open_append = code.label();
    let open_create = code.label();
    let create_retry = code.label();
    let open_directory = code.label();
    let open = code.label();
    let open_retry = code.label();
    let read = code.label();
    let read_retry = code.label();
    let read_copy = code.label();
    let write = code.label();
    let write_copy = code.label();
    let write_ready = code.label();
    let write_retry = code.label();
    let close = code.label();
    let sync = code.label();
    let rename = code.label();
    let unlink = code.label();
    let stat = code.label();
    let lock = code.label();
    let size = code.label();
    let stat_call = code.label();
    let truncate = code.label();
    let path = code.label();
    let path_next = code.label();
    let path_end = code.label();
    let span = code.label();
    let network = code.label();

    code.bind(start);
    code.imm32_64(&[0x48, 0x81, 0xf9], MEMORY_LIMIT - 4); // cmp rcx, last frame
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x8b, 0x3c, 0xcb]); // mov rdi, [rbx+rcx*8]
    code.bytes(&[0x48, 0x8b, 0x74, 0xcb, 0x08]); // mov rsi, [rbx+rcx*8+8]
    code.bytes(&[0x48, 0x8b, 0x54, 0xcb, 0x10]); // mov rdx, [rbx+rcx*8+16]
    for (service, target) in [
        (1, open_read),
        (2, open_append),
        (3, open_create),
        (4, open_directory),
        (5, read),
        (6, write),
        (7, close),
        (8, sync),
        (9, rename),
        (10, unlink),
        (11, stat),
        (12, lock),
        (13, size),
        (14, truncate),
    ] {
        code.bytes(&[0x48, 0x83, 0xf8, service]); // cmp rax, service
        code.branch(EQUAL, target);
    }
    code.jump(network);
    code.bind(done);
    code.bytes(RET);
    code.bind(invalid);
    code.imm32_64(&[0x48, 0xc7, 0xc0], (-22_i32) as u32); // mov rax, -EINVAL
    code.bytes(RET);

    code.bind(open_read);
    code.imm32_64(&[0x41, 0xb9], OPEN_READ); // mov r9d, flags
    code.jump(open);
    code.bind(open_append);
    code.imm32_64(&[0x41, 0xb9], OPEN_APPEND);
    code.jump(open);
    code.bind(open_directory);
    code.imm32_64(&[0x41, 0xb9], OPEN_DIRECTORY);
    code.bind(open);
    code.bytes(&[0x48, 0x89, 0xf8]); // mov rax, rdi
    code.imm32(0xbf, PATH_A);
    code.call(path);
    code.bytes(&[0x48, 0x85, 0xc0]); // test rax, rax
    code.branch(NOT_EQUAL, done);
    code.imm32(0xbf, PATH_A);
    code.bytes(&[0x44, 0x89, 0xce]); // mov esi, r9d
    code.imm32(0xba, 0o600);
    code.bind(open_retry);
    syscall(code, 2);
    retry_interrupted(code, open_retry);
    code.bytes(RET);

    code.bind(open_create);
    copy_entry(code, path, done);
    code.imm32(0xba, OPEN_CREATE);
    code.imm32_64(&[0x41, 0xba], 0o600); // mov r10d, mode
    code.bind(create_retry);
    syscall(code, 257); // openat
    retry_interrupted(code, create_retry);
    code.bytes(RET);

    code.bind(read);
    code.call(span);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.bytes(&[0x49, 0x89, 0xf1]); // mov r9, rsi (Core address)
    code.imm32(0xbe, BUFFER);
    code.bind(read_retry);
    syscall(code, 0);
    retry_interrupted(code, read_retry);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(SIGN, done);
    code.branch(EQUAL, done);
    code.bytes(&[0x4a, 0x8d, 0x3c, 0xcb]); // lea rdi, [rbx+r9*8]
    code.bytes(&[0x48, 0x89, 0xc1]); // mov rcx, rax
    code.bind(read_copy);
    code.bytes(&[0x0f, 0xb6, 0x16]); // movzx edx, byte [rsi]
    code.bytes(&[0x48, 0x89, 0x17]); // mov [rdi], rdx
    code.bytes(&[0x48, 0xff, 0xc6]); // inc rsi
    code.bytes(&[0x48, 0x83, 0xc7, 0x08]); // add rdi, 8
    code.bytes(&[0x48, 0xff, 0xc9]); // dec rcx
    code.branch(NOT_EQUAL, read_copy);
    code.bytes(RET);

    code.bind(write);
    code.call(span);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.bytes(&[0x49, 0x89, 0xf9]); // mov r9, rdi (fd)
    code.bytes(&[0x48, 0x8d, 0x34, 0xf3]); // lea rsi, [rbx+rsi*8]
    code.imm32(0xbf, BUFFER);
    code.bytes(&[0x48, 0x89, 0xd1]); // mov rcx, rdx
    code.bytes(&[0x48, 0x85, 0xc9]); // test rcx, rcx
    code.branch(EQUAL, write_ready);
    code.bind(write_copy);
    code.bytes(&[0x48, 0x8b, 0x06]); // mov rax, [rsi]
    code.imm32_64(&[0x48, 0x3d], 255);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x88, 0x07]); // mov [rdi], al
    code.bytes(&[0x48, 0x83, 0xc6, 0x08]); // add rsi, 8
    code.bytes(&[0x48, 0xff, 0xc7]); // inc rdi
    code.bytes(&[0x48, 0xff, 0xc9]); // dec rcx
    code.branch(NOT_EQUAL, write_copy);
    code.bind(write_ready);
    code.bytes(&[0x4c, 0x89, 0xcf]); // mov rdi, r9
    code.imm32(0xbe, BUFFER);
    code.bind(write_retry);
    syscall(code, 1);
    retry_interrupted(code, write_retry);
    code.bytes(RET);

    code.bind(close);
    syscall(code, 3);
    code.bytes(RET);
    code.bind(sync);
    syscall(code, 74);
    retry_interrupted(code, sync);
    code.bytes(RET);

    code.bind(rename);
    code.bytes(&[0x49, 0x89, 0xd2]); // mov r10, rdx (new path)
    copy_entry(code, path, done);
    code.bytes(&[0x4c, 0x89, 0xd0]); // mov rax, r10
    code.imm32(0xbf, PATH_B);
    code.call(path);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.bytes(&[0x4c, 0x89, 0xcf]); // mov rdi, r9 (old directory fd)
    code.bytes(&[0x4c, 0x89, 0xca]); // mov rdx, r9 (new directory fd)
    code.imm32_64(&[0x41, 0xba], PATH_B); // mov r10d, new path
    syscall(code, 264); // renameat
    code.bytes(RET);

    code.bind(unlink);
    copy_entry(code, path, done);
    code.bytes(&[0x31, 0xd2]); // xor edx, edx (flags)
    syscall(code, 263); // unlinkat
    code.bytes(RET);

    code.bind(stat);
    code.call(stat_call);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.imm32_64(&[0x8b, 0x04, 0x25], BUFFER + 24); // mov eax, st_mode
    code.bytes(RET);

    code.bind(lock);
    code.imm32(0xbe, 6); // LOCK_EX | LOCK_NB
    syscall(code, 73); // flock
    retry_interrupted(code, lock);
    code.bytes(RET);

    code.bind(size);
    code.call(stat_call);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.imm32_64(&[0x48, 0x8b, 0x04, 0x25], BUFFER + 48); // mov rax, st_size
    code.bytes(RET);

    code.bind(stat_call);
    code.imm32(0xbe, BUFFER);
    syscall(code, 5); // fstat
    retry_interrupted(code, stat_call);
    code.bytes(RET);

    code.bind(truncate);
    syscall(code, 77); // ftruncate
    retry_interrupted(code, truncate);
    code.bytes(RET);

    // rax: Core path, rdi: staging buffer. Preserve r9 for the caller.
    code.bind(path);
    code.imm32(0xba, BLOCK);
    code.bind(path_next);
    code.imm32_64(&[0x48, 0x3d], MEMORY_LIMIT);
    code.branch(ABOVE_OR_EQUAL, invalid);
    code.bytes(&[0x48, 0x8b, 0x0c, 0xc3]); // mov rcx, [rbx+rax*8]
    code.imm32_64(&[0x48, 0x81, 0xf9], 255);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x88, 0x0f]); // mov [rdi], cl
    code.bytes(&[0x85, 0xc9]); // test ecx, ecx
    code.branch(EQUAL, path_end);
    code.bytes(&[0x48, 0xff, 0xc0]); // inc rax
    code.bytes(&[0x48, 0xff, 0xc7]); // inc rdi
    code.bytes(&[0xff, 0xca]); // dec edx
    code.branch(NOT_EQUAL, path_next);
    code.jump(invalid);
    code.bind(path_end);
    code.imm32_64(&[0x81, 0xfa], BLOCK);
    code.branch(EQUAL, invalid); // empty path
    code.bytes(&[0x31, 0xc0]); // xor eax, eax
    code.bytes(RET);

    // rsi: Core address, rdx: block length. Leave both intact.
    code.bind(span);
    code.imm32_64(&[0x48, 0x81, 0xfe], MEMORY_LIMIT);
    code.branch(ABOVE, invalid);
    code.imm32_64(&[0x48, 0x81, 0xfa], BLOCK);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x8d, 0x04, 0x16]); // lea rax, [rsi+rdx]
    code.imm32_64(&[0x48, 0x3d], MEMORY_LIMIT);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x31, 0xc0]);
    code.bytes(RET);

    super::net::emit(code, network, invalid, done);
}

// Copy an entry name from rsi. Preserve the directory descriptor in r9.
fn copy_entry(code: &mut Machine, path: Label, done: Label) {
    code.bytes(&[0x49, 0x89, 0xf9]); // mov r9, rdi
    code.bytes(&[0x48, 0x89, 0xf0]); // mov rax, rsi
    code.imm32(0xbf, PATH_A);
    code.call(path);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.bytes(&[0x4c, 0x89, 0xcf]); // mov rdi, r9
    code.imm32(0xbe, PATH_A);
}

pub(super) fn syscall(code: &mut Machine, number: u32) {
    code.imm32(0xb8, number);
    code.bytes(SYSCALL);
}

fn retry_interrupted(code: &mut Machine, target: Label) {
    code.bytes(&[0x83, 0xf8, 0xfc]); // cmp eax, -EINTR
    code.branch(EQUAL, target);
}
