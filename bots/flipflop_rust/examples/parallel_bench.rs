use flipflop_rust::board::{Board, Color};
use flipflop_rust::fast_hash::FastMap;
use flipflop_rust::search::{best_move, best_move_with_cache_threads, Limits, SearchCache};
use std::time::Duration;

fn main() {
    let workers: usize = std::env::args().nth(1).and_then(|x| x.parse().ok()).unwrap_or(4);
    let depth: u32 = std::env::args().nth(2).and_then(|x| x.parse().ok()).unwrap_or(60);
    let positions = [
        Board::initial(5),
        Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::White, 0, 4).unwrap(),
        Board::try_parse("oooaa/oyxyo/ooaoy/ooooo/ooaoo", Color::White, 0, 4).unwrap(),
    ];
    let l = Limits { time_budget: Duration::from_secs(1), max_depth: depth };
    for (index, b) in positions.iter().enumerate() {
        let h = FastMap::default();
        let serial = best_move(b, h.clone(), &l);
        let mut cache = SearchCache::new();
        let parallel = best_move_with_cache_threads(b, h, &l, &mut cache, workers);
        println!("position={} serial move={:?} value={} depth={} nodes={} elapsed={:.3}s", index, serial.best, serial.value, serial.depth, serial.nodes, serial.elapsed.as_secs_f64());
        println!("position={} parallel workers={} move={:?} value={} depth={} nodes={} nps={:.0} elapsed={:.3}s", index, workers, parallel.best, parallel.value, parallel.depth, parallel.nodes, parallel.stats.nps(parallel.elapsed), parallel.elapsed.as_secs_f64());
    }
}

