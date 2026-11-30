use std::env;
use std::hint::black_box;
use std::time::Instant;

fn payload(index: usize, seed: usize) -> i64 {
    ((index * 73 + seed * 31) % 131_072) as i64 - 65_536
}

fn key(index: usize, seed: usize) -> i64 {
    let high = (index * 40_503 + seed * 17) / 256 % 65_536;
    let low = (index * 97 + seed) % 65_536;
    (high as i64) << 32 | low as i64
}

fn input_digest(size: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    for index in 0..size {
        digest = (digest * 257 + payload(index, seed) + 65_536) % 2_147_483_647;
        digest = (digest * 257 + key(index * 2, seed)) % 2_147_483_647;
        digest = (digest * 257 + key(index * 2 + 1, seed)) % 2_147_483_647;
    }
    digest
}

fn grown_capacity(previous: usize, limit: usize) -> usize {
    (previous * 2).max(8).min(limit)
}

fn fill_list(list: &mut Vec<i64>, size: usize, seed: usize) {
    for index in 0..size {
        if list.len() == list.capacity() {
            list.reserve_exact(grown_capacity(list.capacity(), size) - list.len());
        }
        list.push(payload(index, seed));
    }
}

#[derive(Clone, Copy)]
struct Entry {
    key: i64,
    value: i64,
    hash: i64,
}

// Match the SDK's insertion-ordered representation and growth policy.
// Each bucket stores the position in entries plus one, or zero when empty.
struct OrderedMap {
    entries: Vec<Entry>,
    buckets: Vec<usize>,
    limit: usize,
}

impl OrderedMap {
    fn new(limit: usize) -> Self {
        Self {
            entries: Vec::new(),
            buckets: Vec::new(),
            limit,
        }
    }

    fn hash(key: i64) -> i64 {
        (key ^ ((key as u64 >> 32) as i64)).wrapping_mul(0x9e37_79b9)
    }

    fn bucket_for(&self, key: i64, hash: i64) -> usize {
        let size = self.buckets.len();
        let mut slot = hash.rem_euclid(size as i64) as usize;
        loop {
            let position = self.buckets[slot];
            if position == 0 {
                return slot;
            }
            let entry = self.entries[position - 1];
            if entry.hash == hash && entry.key == key {
                return slot;
            }
            slot = (slot + 1) % size;
        }
    }

    fn position(&self, key: i64) -> Option<usize> {
        if self.entries.is_empty() {
            return None;
        }
        let slot = self.bucket_for(key, Self::hash(key));
        self.buckets[slot].checked_sub(1)
    }

    fn fill_buckets(&mut self) {
        self.buckets.fill(0);
        for (position, entry) in self.entries.iter().enumerate() {
            let slot = self.bucket_for(entry.key, entry.hash);
            self.buckets[slot] = position + 1;
        }
    }

    fn put(&mut self, key: i64, value: i64) -> Option<i64> {
        if let Some(position) = self.position(key) {
            return Some(std::mem::replace(&mut self.entries[position].value, value));
        }
        let len = self.entries.len();
        assert!(len < self.limit);
        if len == self.entries.capacity() {
            let capacity = grown_capacity(self.entries.capacity(), self.limit);
            self.entries.reserve_exact(capacity - len);
            self.buckets = vec![0; capacity * 2];
            self.fill_buckets();
        }
        let hash = Self::hash(key);
        let slot = self.bucket_for(key, hash);
        self.buckets[slot] = len + 1;
        self.entries.push(Entry { key, value, hash });
        None
    }

    fn get(&self, key: i64) -> Option<i64> {
        self.position(key).map(|index| self.entries[index].value)
    }

    fn remove(&mut self, key: i64) -> Option<i64> {
        let position = self.position(key)?;
        let entry = self.entries.remove(position);
        self.fill_buckets();
        Some(entry.value)
    }
}

fn fill_map(map: &mut OrderedMap, size: usize, seed: usize) {
    for index in 0..size {
        assert_eq!(map.put(key(index * 2, seed), payload(index, seed)), None);
    }
}

fn append_lists(work: usize, size: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    let mut sample = seed % size;
    for _ in 0..work {
        let mut list = Vec::new();
        fill_list(&mut list, size, seed);
        let list = black_box(list);
        digest += list.len() as i64 + list[sample];
        sample = (sample + 17) % size;
    }
    digest
}

fn access_list(list: &[i64], work: usize, size: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    let mut index = seed % size;
    for _ in 0..work * size {
        digest += list[index];
        index = (index + 17) % size;
    }
    digest
}

fn walk_list(list: &[i64], work: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    for _ in 0..work {
        for &value in black_box(list) {
            digest += value;
        }
    }
    digest
}

fn insert_maps(work: usize, size: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    let mut sample = seed % size;
    for _ in 0..work {
        let mut map = OrderedMap::new(size);
        fill_map(&mut map, size, seed);
        let map = black_box(map);
        digest += map.entries.len() as i64 + map.entries[sample].value;
        sample = (sample + 17) % size;
    }
    digest
}

fn lookup_map(map: &OrderedMap, work: usize, size: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    let mut index = seed % size;
    for _ in 0..work * size {
        digest += map.get(key(index * 2, seed)).unwrap() + 1;
        assert_eq!(map.get(key(index * 2 + 1, seed)), None);
        digest += 3;
        index = (index + 17) % size;
    }
    digest
}

fn recycle_entries(map: &mut OrderedMap, work: usize, size: usize, seed: usize) -> i64 {
    let mut digest = seed as i64;
    let mut index = seed % size;
    for _ in 0..work * size {
        let present = key(index * 2, seed);
        digest += map.remove(present).unwrap() + 1;
        assert_eq!(map.remove(key(index * 2 + 1, seed)), None);
        digest += 3;
        assert_eq!(map.put(present, payload(index, seed)), None);
        index = (index + 17) % size;
    }
    digest
}

fn check_map(map: &OrderedMap, size: usize, seed: usize, recycled: bool) {
    assert_eq!(map.entries.len(), size);
    for (position, entry) in map.entries.iter().enumerate() {
        let index = if recycled {
            (seed + 17 * position) % size
        } else {
            position
        };
        assert_eq!(
            (entry.key, entry.value),
            (key(index * 2, seed), payload(index, seed))
        );
    }
}

fn main() {
    let args: Vec<_> = env::args().collect();
    assert_eq!(args.len(), 5);
    let work: usize = args[2].parse().unwrap();
    let size: usize = args[3].parse().unwrap();
    let seed: usize = args[4].parse().unwrap();
    assert!((1..=200_000_000).contains(&work));
    assert!(matches!(size, 64 | 4096) && seed <= 65_535);

    let command = args[1].as_str();
    let mut list = Vec::new();
    let mut map = OrderedMap::new(size);
    if command.starts_with("list-") {
        fill_list(&mut list, size, seed);
        assert_eq!(list.len(), size);
        for (index, value) in list.iter().enumerate() {
            assert_eq!(*value, payload(index, seed));
        }
    } else {
        fill_map(&mut map, size, seed);
        check_map(&map, size, seed, false);
    }

    let sample = |work, map: &mut OrderedMap| match command {
        "list-append" => append_lists(work, size, seed),
        "list-access" => access_list(black_box(&list), work, size, seed),
        "list-walk" => walk_list(&list, work, seed),
        "map-insert" => insert_maps(work, size, seed),
        "map-lookup" => lookup_map(black_box(map), work, size, seed),
        "map-remove-restore" => recycle_entries(black_box(map), work, size, seed),
        _ => panic!("unknown collection benchmark"),
    };
    let warmup = sample(work / 20 + 1, &mut map);
    if command == "map-remove-restore" {
        check_map(&map, size, seed, true);
    }
    let start = Instant::now();
    let digest = sample(work, &mut map);
    let elapsed = start.elapsed();
    if command == "map-remove-restore" {
        check_map(&map, size, seed, true);
    }

    println!("elapsed_ns={}", elapsed.as_nanos());
    println!("input_digest={}", input_digest(size, seed));
    println!("digest={digest}");
    println!("warmup_digest={warmup}");
}
