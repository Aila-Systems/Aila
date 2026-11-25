pub(super) const PAGE: usize = 4096;
pub(super) const IMAGE_BASE: u32 = 0x0040_0000;
pub(super) const DATA_BASE: u32 = 0x0060_0000;
pub(super) const CORE_MEMORY: u32 = DATA_BASE + 15 * PAGE as u32;
pub(super) const STACK_TOP: u32 = CORE_MEMORY
    + (super::MEMORY_WORDS * 8) as u32
    + (super::CALL_DEPTH * super::super::REGISTERS * 8) as u32
    + PAGE as u32;

const ELF_HEADER: u16 = 64;
const PROGRAM_HEADER: u16 = 56;
const PROGRAM_HEADERS: u16 = 3;
const PT_LOAD: u32 = 1;
const PT_GNU_STACK: u32 = 0x6474_e551;
const READ_EXECUTE: u32 = 5;
const READ_WRITE: u32 = 6;

pub(super) fn executable(code: &[u8]) -> Result<Vec<u8>, String> {
    let text_end = PAGE + code.len();
    let data_offset = text_end.next_multiple_of(PAGE);
    if data_offset > (DATA_BASE - IMAGE_BASE) as usize {
        return Err("machine code exceeds the available ELF text range".into());
    }

    let entry = u64::from(IMAGE_BASE) + PAGE as u64;
    let mut image = Vec::with_capacity(data_offset);
    image.extend_from_slice(b"\x7fELF\x02\x01\x01\x00\x00"); // ELF64, little endian, System V
    image.resize(16, 0);
    image.extend_from_slice(&2_u16.to_le_bytes()); // ET_EXEC
    image.extend_from_slice(&62_u16.to_le_bytes()); // EM_X86_64
    image.extend_from_slice(&1_u32.to_le_bytes()); // EV_CURRENT
    image.extend_from_slice(&entry.to_le_bytes());
    image.extend_from_slice(&u64::from(ELF_HEADER).to_le_bytes()); // program header offset
    image.extend_from_slice(&0_u64.to_le_bytes()); // no section table
    image.extend_from_slice(&0_u32.to_le_bytes()); // flags
    for value in [ELF_HEADER, PROGRAM_HEADER, PROGRAM_HEADERS, 0, 0, 0] {
        image.extend_from_slice(&value.to_le_bytes());
    }
    segment(
        &mut image,
        PT_LOAD,
        READ_EXECUTE,
        [
            0,
            u64::from(IMAGE_BASE),
            text_end as u64,
            text_end as u64,
            PAGE as u64,
        ],
    );
    segment(
        &mut image,
        PT_LOAD,
        READ_WRITE,
        [
            data_offset as u64,
            u64::from(DATA_BASE),
            0,
            u64::from(STACK_TOP - DATA_BASE),
            PAGE as u64,
        ],
    );
    segment(&mut image, PT_GNU_STACK, READ_WRITE, [0, 0, 0, 0, 16]);
    image.resize(PAGE, 0);
    image.extend_from_slice(code);
    image.resize(data_offset, 0);
    Ok(image)
}

fn segment(
    image: &mut Vec<u8>,
    kind: u32,
    flags: u32,
    [offset, address, file, memory, alignment]: [u64; 5],
) {
    image.extend_from_slice(&kind.to_le_bytes());
    image.extend_from_slice(&flags.to_le_bytes());
    for field in [offset, address, address, file, memory, alignment] {
        image.extend_from_slice(&field.to_le_bytes());
    }
}
