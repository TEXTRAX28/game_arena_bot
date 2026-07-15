use std::collections::HashMap;
use std::time::Instant;
use flipflop_rust::fast_hash::FastMap;

fn main() {
    const N: u64 = 3_000_000;

    let start = Instant::now();
    let mut m: HashMap<u64, i32> = HashMap::new();
    for i in 0..N {
        let k = i.wrapping_mul(2654435761);
        *m.entry(k).or_insert(0) += 1;
        std::hint::black_box(m.get(&k));
    }
    println!("default HashMap: {:?} ({} entries)", start.elapsed(), m.len());

    let start = Instant::now();
    let mut m: FastMap<u64, i32> = FastMap::default();
    for i in 0..N {
        let k = i.wrapping_mul(2654435761);
        *m.entry(k).or_insert(0) += 1;
        std::hint::black_box(m.get(&k));
    }
    println!("FastMap: {:?} ({} entries)", start.elapsed(), m.len());
}
