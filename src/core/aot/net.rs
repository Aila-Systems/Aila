use super::elf::{DATA_BASE, PAGE};
use super::io::syscall;
use super::{ABOVE_OR_EQUAL, EQUAL, Label, MEMORY_WORDS, Machine, NOT_EQUAL, RET};

const PAYLOAD: u32 = DATA_BASE + 6 * PAGE as u32;
const CONTROL: u32 = PAYLOAD + 8 * PAGE as u32;
const SCRATCH_SIZE: u32 = 9 * PAGE as u32;
const PAYLOAD_SIZE: u32 = 8 * PAGE as u32;
const ADDRESS_SIZE: u32 = 128;
const ADDRESS_LENGTH: u32 = CONTROL + ADDRESS_SIZE;
const CLOCK: u32 = CONTROL + 1024;
const ABOVE: u8 = 0x87;
const SOCKET_FLAGS: u32 = 0x80800; // SOCK_CLOEXEC | SOCK_NONBLOCK

// Each pointed-to kernel object lives in the packed socket staging area.
// rax is the operation and rdi, rsi, rdx hold the three frame arguments.
pub(super) fn emit(code: &mut Machine, start: Label, invalid: Label, done: Label) {
    let copy_in = code.label();
    let copy_out = code.label();
    let copy_span = code.label();
    let pack_next = code.label();
    let unpack_next = code.label();
    let socket = code.label();
    let socket_tcp = code.label();
    let socket_udp = code.label();
    let socket_open = code.label();
    let socket_route = code.label();
    let socket_generic = code.label();
    let socket_netlink = code.label();
    let bind = code.label();
    let listen = code.label();
    let accept = code.label();
    let connect = code.label();
    let send = code.label();
    let send_ready = code.label();
    let receive = code.label();
    let receive_ready = code.label();
    let socket_error = code.label();
    let local_address = code.label();
    let poll = code.label();
    let clock = code.label();
    let shutdown = code.label();
    let bind_device = code.label();
    let peer_user = code.label();
    let get_option = code.label();
    let real_time = code.label();
    let clock_call = code.label();
    let random = code.label();

    code.bind(start);
    for (service, target) in [
        (20, copy_in),
        (21, copy_out),
        (22, socket),
        (23, bind),
        (24, listen),
        (25, accept),
        (26, connect),
        (27, send),
        (28, receive),
        (29, socket_error),
        (30, local_address),
        (31, poll),
        (32, clock),
        (33, shutdown),
        (34, bind_device),
        (35, peer_user),
        (36, real_time),
        (37, random),
    ] {
        code.bytes(&[0x48, 0x83, 0xf8, service]); // cmp rax, service
        code.branch(EQUAL, target);
    }
    code.imm32_64(&[0x48, 0xc7, 0xc0], 0xffff_ffda); // mov rax, -ENOSYS
    code.bytes(RET);

    code.bind(copy_in);
    code.call(copy_span);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.bytes(&[0x48, 0x85, 0xd2]); // test rdx, rdx
    code.branch(EQUAL, done);
    code.bind(pack_next);
    code.bytes(&[0x48, 0x8b, 0x0f]); // mov rcx, [rdi]
    code.imm32_64(&[0x48, 0x81, 0xf9], 255);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x88, 0x0e]); // mov [rsi], cl
    advance_copy(code, pack_next);
    code.bytes(RET);

    code.bind(copy_out);
    code.call(copy_span);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.bytes(&[0x48, 0x85, 0xd2]);
    code.branch(EQUAL, done);
    code.bind(unpack_next);
    code.bytes(&[0x0f, 0xb6, 0x0e]); // movzx ecx, byte [rsi]
    code.bytes(&[0x48, 0x89, 0x0f]); // mov [rdi], rcx
    advance_copy(code, unpack_next);
    code.bytes(RET);

    code.bind(copy_span);
    code.imm32_64(&[0x48, 0x81, 0xff], MEMORY_WORDS as u32); // cmp rdi, Core limit
    code.branch(ABOVE, invalid);
    code.imm32_64(&[0x48, 0x81, 0xfe], SCRATCH_SIZE);
    code.branch(ABOVE, invalid);
    code.imm32_64(&[0x48, 0x81, 0xfa], SCRATCH_SIZE);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x8d, 0x04, 0x16]); // lea rax, [rsi+rdx]
    code.imm32_64(&[0x48, 0x3d], SCRATCH_SIZE);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x8d, 0x04, 0x17]); // lea rax, [rdi+rdx]
    code.imm32_64(&[0x48, 0x3d], MEMORY_WORDS as u32);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x8d, 0x3c, 0xfb]); // lea rdi, [rbx+rdi*8]
    code.imm32_64(&[0x48, 0x81, 0xc6], PAYLOAD); // add rsi, packed base
    code.bytes(&[0x31, 0xc0]);
    code.bytes(RET);

    code.bind(socket);
    code.bytes(&[0x48, 0x83, 0xff, 2]); // cmp rdi, TCP kind
    code.branch(EQUAL, socket_tcp);
    code.bytes(&[0x48, 0x83, 0xff, 3]); // cmp rdi, UDP kind
    code.branch(EQUAL, socket_udp);
    code.bytes(&[0x48, 0x83, 0xff, 4]); // cmp rdi, route Netlink kind
    code.branch(EQUAL, socket_route);
    code.bytes(&[0x48, 0x83, 0xff, 5]); // cmp rdi, generic Netlink kind
    code.branch(EQUAL, socket_generic);
    code.bytes(&[0x48, 0x83, 0xff, 1]); // cmp rdi, Unix stream kind
    code.branch(NOT_EQUAL, invalid);
    code.jump(socket_open); // rdi is already AF_UNIX
    code.bind(socket_tcp);
    code.imm32(0xbf, 2); // AF_INET
    code.bind(socket_open);
    code.imm32(0xbe, SOCKET_FLAGS | 1); // SOCK_STREAM
    code.bytes(&[0x31, 0xd2]);
    syscall(code, 41);
    code.bytes(RET);
    code.bind(socket_udp);
    code.imm32(0xbf, 2);
    code.imm32(0xbe, SOCKET_FLAGS | 2); // SOCK_DGRAM
    code.bytes(&[0x31, 0xd2]);
    syscall(code, 41);
    code.bytes(RET);
    code.bind(socket_route);
    code.bytes(&[0x31, 0xd2]); // NETLINK_ROUTE
    code.jump(socket_netlink);
    code.bind(socket_generic);
    code.imm32(0xba, 16); // NETLINK_GENERIC
    code.bind(socket_netlink);
    code.imm32(0xbf, 16); // AF_NETLINK
    code.imm32(0xbe, SOCKET_FLAGS | 3); // SOCK_RAW
    syscall(code, 41);
    code.bytes(RET);

    code.bind(bind);
    socket_address(code, invalid);
    syscall(code, 49);
    code.bytes(RET);
    code.bind(listen);
    code.imm32_64(&[0x48, 0x81, 0xfe], 4096); // cmp rsi, supported backlog
    code.branch(ABOVE, invalid);
    syscall(code, 50);
    code.bytes(RET);
    code.bind(accept);
    code.bytes(&[0x31, 0xf6, 0x31, 0xd2]); // xor esi, esi; xor edx, edx
    code.imm32_64(&[0x41, 0xba], SOCKET_FLAGS);
    syscall(code, 288);
    code.bytes(RET);
    code.bind(connect);
    socket_address(code, invalid);
    syscall(code, 42);
    code.bytes(RET);

    code.bind(send);
    code.imm32_64(&[0x48, 0x81, 0xfa], ADDRESS_SIZE);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x49, 0x89, 0xd1]); // mov r9, address length
    payload_argument(code, invalid);
    code.imm32_64(&[0x41, 0xba], 0x4000); // MSG_NOSIGNAL
    code.bytes(&[0x41, 0x50, 0x45, 0x31, 0xc0]); // push r8; xor r8d, r8d
    code.bytes(&[0x4d, 0x85, 0xc9]); // test r9, r9
    code.branch(EQUAL, send_ready);
    code.imm32_64(&[0x41, 0xb8], CONTROL); // mov r8d, endpoint
    code.bind(send_ready);
    socket_call_saved(code, 44);

    code.bind(receive);
    code.bytes(&[0x48, 0x83, 0xfa, 1]); // cmp rdx, datagram mode
    code.branch(ABOVE, invalid);
    code.bytes(&[0x49, 0x89, 0xd2]); // mov r10, mode
    payload_argument(code, invalid);
    code.bytes(&[0x41, 0x50, 0x45, 0x31, 0xc0]); // push r8; xor r8d, r8d
    code.bytes(&[0x45, 0x31, 0xc9]); // xor r9d, r9d
    code.bytes(&[0x4d, 0x85, 0xd2]); // test r10, r10
    code.branch(EQUAL, receive_ready);
    code.imm32_64(&[0x41, 0xba], 0x20); // MSG_TRUNC
    code.imm32_64(&[0x41, 0xb8], CONTROL);
    code.imm32_64(&[0x41, 0xb9], ADDRESS_LENGTH);
    store_u32(code, ADDRESS_LENGTH, ADDRESS_SIZE);
    code.bind(receive_ready);
    socket_call_saved(code, 45);

    code.bind(socket_error);
    code.imm32(0xbe, 4); // option length
    code.imm32(0xba, 4); // SO_ERROR
    code.call(get_option);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.imm32_64(&[0x8b, 0x04, 0x25], CONTROL); // mov eax, [optval]
    code.bytes(&[0x48, 0xf7, 0xd8]); // neg rax
    code.bytes(RET);

    code.bind(peer_user);
    code.imm32(0xbe, 12); // struct ucred
    code.imm32(0xba, 17); // SO_PEERCRED
    code.call(get_option);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.imm32_64(&[0x8b, 0x04, 0x25], CONTROL + 4); // mov eax, ucred.uid
    code.bytes(RET);

    code.bind(get_option);
    code.imm32_64(&[0x89, 0x34, 0x25], ADDRESS_LENGTH); // mov [optlen], esi
    code.imm32(0xbe, 1); // SOL_SOCKET
    code.imm32_64(&[0x41, 0xba], CONTROL);
    code.bytes(&[0x41, 0x50]);
    code.imm32_64(&[0x41, 0xb8], ADDRESS_LENGTH);
    socket_call_saved(code, 55);

    code.bind(local_address);
    store_u32(code, ADDRESS_LENGTH, ADDRESS_SIZE);
    code.imm32(0xbe, CONTROL);
    code.imm32(0xba, ADDRESS_LENGTH);
    syscall(code, 51);
    code.bytes(RET);

    code.bind(poll);
    code.imm32_64(&[0x48, 0x81, 0xff], 128); // cmp rdi, supported pollfd count
    code.branch(ABOVE, invalid);
    code.imm32_64(&[0x48, 0x81, 0xfe], 0x7fff_ffff);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x89, 0xf2]); // mov edx, esi (timeout)
    code.bytes(&[0x48, 0x89, 0xfe]); // mov rsi, rdi (count)
    code.imm32(0xbf, CONTROL);
    syscall(code, 7);
    code.bytes(RET);

    code.bind(clock);
    code.imm32(0xbf, 1); // CLOCK_MONOTONIC
    code.jump(clock_call);
    code.bind(real_time);
    code.bytes(&[0x31, 0xff]); // xor edi, edi (CLOCK_REALTIME)
    code.bind(clock_call);
    code.imm32(0xbe, CLOCK);
    syscall(code, 228);
    code.bytes(&[0x48, 0x85, 0xc0]);
    code.branch(NOT_EQUAL, done);
    code.imm32_64(&[0x48, 0x69, 0x3e], 1000); // imul rdi, [rsi], 1000
    code.bytes(&[0x48, 0x8b, 0x46, 0x08]); // mov rax, [rsi+8]
    code.bytes(&[0x31, 0xd2]);
    code.imm32(0xb9, 1_000_000);
    code.bytes(&[0x48, 0xf7, 0xf1]); // div rcx
    code.bytes(&[0x48, 0x01, 0xf8]); // add rax, rdi
    code.bytes(RET);

    code.bind(shutdown);
    code.bytes(&[0x48, 0x83, 0xfe, 2]);
    code.branch(ABOVE, invalid);
    syscall(code, 48);
    code.bytes(RET);

    code.bind(bind_device);
    code.bytes(&[0x48, 0x83, 0xfe, 17]); // cmp rsi, IFNAMSIZ + 1
    code.branch(ABOVE_OR_EQUAL, invalid);
    code.bytes(&[0x41, 0x50]);
    code.bytes(&[0x41, 0x89, 0xf0]); // mov r8d, esi (optlen)
    code.imm32(0xbe, 1); // SOL_SOCKET
    code.imm32(0xba, 25); // SO_BINDTODEVICE
    code.imm32_64(&[0x41, 0xba], CONTROL);
    socket_call_saved(code, 54);

    code.bind(random);
    code.imm32_64(&[0x48, 0x81, 0xff], PAGE as u32);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x89, 0xfe]); // mov rsi, rdi (count)
    code.imm32(0xbf, PAYLOAD);
    code.bytes(&[0x31, 0xd2]); // flags
    syscall(code, 318); // getrandom
    code.bytes(RET);
}

fn advance_copy(code: &mut Machine, next: Label) {
    code.bytes(&[0x48, 0x83, 0xc7, 0x08]); // add rdi, 8
    code.bytes(&[0x48, 0xff, 0xc6]); // inc rsi
    code.bytes(&[0x48, 0xff, 0xca]); // dec rdx
    code.branch(NOT_EQUAL, next);
}

fn socket_address(code: &mut Machine, invalid: Label) {
    code.imm32_64(&[0x48, 0x81, 0xfe], ADDRESS_SIZE);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x89, 0xf2]); // mov edx, esi (socklen)
    code.imm32(0xbe, CONTROL);
}

fn payload_argument(code: &mut Machine, invalid: Label) {
    code.imm32_64(&[0x48, 0x81, 0xfe], PAYLOAD_SIZE);
    code.branch(ABOVE, invalid);
    code.bytes(&[0x48, 0x89, 0xf2]); // mov rdx, rsi (count)
    code.imm32(0xbe, PAYLOAD);
}

fn socket_call_saved(code: &mut Machine, number: u32) {
    syscall(code, number);
    code.bytes(&[0x41, 0x58]); // pop r8 (Core stdout limit)
    code.bytes(RET);
}

fn store_u32(code: &mut Machine, address: u32, value: u32) {
    code.imm32_64(&[0xc7, 0x04, 0x25], address); // mov dword [address], value
    code.bytes(&value.to_le_bytes());
}
