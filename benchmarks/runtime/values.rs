use std::env;
use std::time::Instant;

#[derive(Clone, Copy)]
struct Reading {
    x: i64,
    y: i64,
    sequence: i64,
}

fn sample_at(index: usize, seed: i64) -> i64 {
    (index as i64 * 73 + seed * 13) % 65536 - 32768
}

fn consume(record: Reading, delta: i64) -> i64 {
    record.x * 3 + record.y * 5 + record.sequence + delta
}

fn create_records(operations: usize, size: usize, seed: i64) -> i64 {
    let mut state = seed;
    let mut digest = seed;
    for _ in 0..operations {
        state = (state * 17 + 11) % 65536;
        let record = Reading {
            x: state - 32768,
            y: (state + size as i64) % 257,
            sequence: state / 8,
        };
        digest += consume(record, state % 17);
    }
    digest
}

fn pass_records(operations: usize, seed: i64, record: Reading) -> i64 {
    let mut state = seed;
    let mut digest = seed;
    for _ in 0..operations {
        state = (state * 17 + 11) % 65536;
        digest += consume(record, state);
    }
    digest
}

fn list_slices(operations: usize, size: usize, seed: i64, list: &[i64]) -> i64 {
    let mut digest = seed;
    let mut start = seed as usize % size;
    for _ in 0..operations {
        let tail = &list[start..size];
        let length = tail.len();
        digest += length as i64 + tail[0] * 3 + tail[length - 1] * 5;
        start = (start + 17) % size;
    }
    digest
}

fn fixture_digest(size: usize, seed: i64, list: &[i64]) -> i64 {
    let mut digest = seed * 65537 + size as i64;
    for (index, &value) in list.iter().enumerate() {
        assert_eq!(value, sample_at(index, seed));
        digest = (digest * 257 + value + 32768) % 2147483647;
    }
    digest
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let work: usize = args[2].parse().unwrap();
    let size: usize = args[3].parse().unwrap();
    let seed: i64 = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!(matches!(size, 64 | 4096) && (0..=65535).contains(&seed));

    let command = args[1].as_str();
    let record = Reading {
        x: seed - 32768,
        y: seed % 257,
        sequence: size as i64,
    };
    let list: Vec<i64> = if command == "list-slice" {
        (0..size).map(|index| sample_at(index, seed)).collect()
    } else {
        Vec::new()
    };
    let sample = |work| match command {
        "record-create" => create_records(work * size, size, seed),
        "record-pass" => pass_records(work * size, seed, record),
        "list-slice" => list_slices(work * size, size, seed, &list),
        _ => panic!("unknown value benchmark"),
    };
    let input = fixture_digest(size, seed, &list);
    let warmup = sample(work / 20 + 1);
    let begin = Instant::now();
    let digest = sample(work);
    let elapsed = begin.elapsed();
    assert_eq!(fixture_digest(size, seed, &list), input);

    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={input}");
    println!("digest={digest}");
    println!("warmup_digest={warmup}");
}
