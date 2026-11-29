use std::hint::black_box;

pub fn prepare_memory(size: usize, seed: i64) -> (Vec<i64>, Vec<usize>, i64) {
    let mut state = seed;
    let mut digest = 0;
    let mut cells = Vec::with_capacity(size);
    let mut offsets = Vec::with_capacity(size);
    for index in 0..size {
        state = (state * 1664525 + 1013904223) % (1i64 << 32);
        let value = state * 65536 + index as i64;
        state = (state * 1664525 + 1013904223) % (1i64 << 32);
        let offset = (state / 65536) as usize % size;
        cells.push(value);
        offsets.push(offset);
        digest = (digest * 257 + value + offset as i64) % 2147483647;
    }
    (cells, offsets, digest)
}

pub fn memory_digest(cells: &[i64]) -> i64 {
    cells
        .iter()
        .fold(0, |digest, &value| (digest * 257 + value) % 2147483647)
}

pub fn run_memory(mode: &str, seed: i64, work: i64, cells: &mut [i64], offsets: &[usize]) -> i64 {
    let increment = seed + 1;
    let mut total = seed;
    for _ in 0..work {
        match mode {
            "memory-read-sequential" | "memory-list-sum" => {
                for &value in black_box(&*cells) {
                    total = total.wrapping_add(value);
                }
            }
            "memory-read-random" => {
                let input = black_box(&*cells);
                for &offset in offsets {
                    total = total.wrapping_add(input[offset]);
                }
            }
            "memory-update-sequential" => {
                for cell in &mut *cells {
                    let value = *cell;
                    total = total.wrapping_add(value);
                    *cell = value.wrapping_add(increment);
                }
            }
            "memory-update-random" => {
                for &offset in offsets {
                    let value = cells[offset];
                    total = total.wrapping_add(value);
                    cells[offset] = value.wrapping_add(increment);
                }
            }
            _ => panic!("unknown memory kernel {mode}"),
        }
    }
    total
}
