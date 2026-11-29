use std::env;
use std::hint::black_box;
use std::time::Instant;

const PAGE: usize = 4096;
const CORE_BASE_CELL: usize = 300_000;

fn initialize(length: usize, seed: i64) -> Vec<i64> {
    let mut state = seed;
    (0..length)
        .map(|index| {
            state = (state * 1664525 + 1013904223) % (1i64 << 32);
            state * 65536 + index as i64
        })
        .collect()
}

fn digest(cells: &[i64]) -> i64 {
    cells
        .iter()
        .fold(0, |sum, &value| (sum * 257 + value) % 2147483647)
}

fn transfer(cells: &mut [i64], destination: usize, source: usize, size: usize, work: i64) {
    for _ in 0..work {
        black_box(&mut *cells).copy_within(source..source + size, destination);
    }
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let work: i64 = args[2].parse().unwrap();
    let size: usize = args[3].parse().unwrap();
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!((1..=65536).contains(&size));
    assert!((0..=65535).contains(&seed));
    let (length, destination, source) = match args[1].as_str() {
        "copy-disjoint" => (2 * size + 3, size + 2, 1),
        "copy-overlap-left" => (size + 3, 1, 2),
        "copy-overlap-right" => (size + 3, 2, 1),
        mode => panic!("unknown copy kernel {mode}"),
    };
    let initial = initialize(length, seed);
    let input = digest(&initial);
    let cell_bytes = std::mem::size_of::<i64>();
    let mut storage = vec![0; length + PAGE / cell_bytes];
    let core_offset = CORE_BASE_CELL * cell_bytes % PAGE;
    let storage_offset = storage.as_ptr() as usize % PAGE;
    let start_cell = (core_offset + PAGE - storage_offset) % PAGE / cell_bytes;
    let cells = &mut storage[start_cell..start_cell + length];
    cells.copy_from_slice(&initial);
    transfer(cells, destination, source, size, work / 20 + 1);
    let warmup = digest(cells);
    cells.copy_from_slice(&initial);

    let start = Instant::now();
    transfer(cells, destination, source, size, black_box(work));
    let elapsed = start.elapsed();

    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={input}");
    println!("digest={}", digest(cells));
    println!("warmup_digest={warmup}");
}
