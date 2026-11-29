use std::hint::black_box;

pub fn byte_kernel_mode(mode: &str) -> u8 {
    match mode {
        "byte-find-tail" => 1,
        "byte-find-miss" => 2,
        "byte-equal" => 3,
        "byte-different-tail" => 4,
        _ => 0,
    }
}

pub fn prepare_byte_input(size: i64, seed: i64, mark_tail: bool) -> Vec<u8> {
    let mut state = seed;
    (0..size)
        .map(|index| {
            state = (state * 17 + 11) % 65536;
            if mark_tail && index == size - 1 {
                255
            } else {
                (state / 512) as u8
            }
        })
        .collect()
}

pub fn run_byte_kernel(mode: u8, input: &[u8], peer: &[u8], work: i64, seed: i64) -> i64 {
    let mut result = seed;
    if mode <= 2 {
        for _ in 0..work {
            let index = black_box(input).iter().position(|&value| value == 255);
            result += index.map_or(-1, |i| i as i64);
        }
    } else {
        for _ in 0..work {
            if black_box(input) == black_box(peer) {
                result += 1;
            }
        }
    }
    result
}
