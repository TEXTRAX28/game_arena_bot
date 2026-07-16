//! Reproducible search benchmark for competition tuning.
//!
//! Examples:
//!   cargo run --release --features search-stats --example search_bench -- --mode depth --depth 8
//!   cargo run --release --features search-stats --example search_bench -- --mode time --time-ms 1000

use flipflop_rust::board::{pos_to_str, Board, Color, Move};
use flipflop_rust::fast_hash::FastMap;
use flipflop_rust::search::{best_move, repetition_key, Limits, RepetitionKey, SearchResult};
use std::env;
use std::process::Command;
use std::time::Duration;

#[derive(Clone, Copy)]
enum Mode {
    Depth(u32),
    Time(Duration),
}

#[derive(Clone, Copy)]
struct Config {
    mode: Mode,
    warmups: usize,
    samples: usize,
}

struct Position {
    name: &'static str,
    board: Board,
    history: FastMap<RepetitionKey, u32>,
}

fn usage() -> &'static str {
    "search_bench [--mode depth|time] [--depth N] [--time-ms N] [--warmups N] [--samples N]"
}

fn parse_value<T: std::str::FromStr>(args: &[String], index: &mut usize, flag: &str) -> T {
    *index += 1;
    args.get(*index)
        .unwrap_or_else(|| panic!("missing value after {flag}\n{}", usage()))
        .parse()
        .unwrap_or_else(|_| panic!("invalid value for {flag}\n{}", usage()))
}

fn config() -> Config {
    let args: Vec<String> = env::args().collect();
    let mut mode_name = "depth";
    let mut depth = 8;
    let mut time_ms = 1_000;
    let mut warmups = 1;
    let mut samples = 5;
    let mut i = 1;
    while i < args.len() {
        match args[i].as_str() {
            "--mode" => {
                i += 1;
                mode_name = args
                    .get(i)
                    .unwrap_or_else(|| panic!("missing value after --mode\n{}", usage()));
            }
            "--depth" => depth = parse_value(&args, &mut i, "--depth"),
            "--time-ms" => time_ms = parse_value(&args, &mut i, "--time-ms"),
            "--warmups" => warmups = parse_value(&args, &mut i, "--warmups"),
            "--samples" => samples = parse_value(&args, &mut i, "--samples"),
            "--help" | "-h" => {
                println!("{}", usage());
                std::process::exit(0);
            }
            other => panic!("unknown argument {other:?}\n{}", usage()),
        }
        i += 1;
    }
    assert!(
        (1..=99).contains(&samples) && samples % 2 == 1,
        "--samples must be an odd number from 1 through 99"
    );
    assert!(warmups <= 100, "--warmups must be at most 100");
    assert!(
        (1..=60).contains(&depth),
        "--depth must be from 1 through 60"
    );
    assert!(
        (1..=60_000).contains(&time_ms),
        "--time-ms must be from 1 through 60000"
    );
    let mode = match mode_name {
        "depth" => Mode::Depth(depth),
        "time" => Mode::Time(Duration::from_millis(time_ms)),
        other => panic!("invalid --mode {other:?}; expected depth or time"),
    };
    Config {
        mode,
        warmups,
        samples,
    }
}

fn positions() -> Vec<Position> {
    let mut near_stale = Board::initial(5);
    near_stale.since_capture = 48;
    let mut repetition_history = FastMap::default();
    repetition_history.insert(repetition_key(&near_stale), 1);
    vec![
        Position {
            name: "5x5-opening",
            board: Board::initial(5),
            history: FastMap::default(),
        },
        Position {
            name: "5x5-quiet-midgame",
            board: Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::White, 0, 4)
                .expect("benchmark midgame must parse"),
            history: FastMap::default(),
        },
        Position {
            name: "5x5-quiet-midgame-black",
            board: Board::try_parse("aooaa/booyo/oyooo/ooooo/xooox", Color::Black, 0, 4)
                .expect("benchmark black midgame must parse"),
            history: FastMap::default(),
        },
        Position {
            name: "5x5-forced-goal-recapture",
            board: Board::try_parse("oooaa/oyxyo/ooaoy/ooooo/ooaoo", Color::White, 0, 4)
                .expect("benchmark tactical position must parse"),
            history: FastMap::default(),
        },
        Position {
            name: "5x5-near-stale-with-prior-root",
            board: near_stale,
            history: repetition_history,
        },
    ]
}

fn limits(mode: Mode) -> Limits {
    match mode {
        Mode::Depth(depth) => Limits {
            time_budget: Duration::from_secs(3_600),
            max_depth: depth,
        },
        Mode::Time(time_budget) => Limits {
            time_budget,
            max_depth: 60,
        },
    }
}

fn move_string(m: Option<Move>, n: u8) -> String {
    match m {
        Some(m) => format!("{}->{}", pos_to_str(m.from, n), pos_to_str(m.to, n)),
        None => "none".to_string(),
    }
}

fn main() {
    if cfg!(debug_assertions) {
        eprintln!("search_bench requires --release; debug timings are not comparable");
        std::process::exit(2);
    }
    let config = config();
    let mode_label = match config.mode {
        Mode::Depth(depth) => format!("fixed-depth={depth}"),
        Mode::Time(duration) => format!("fixed-time={}ms", duration.as_millis()),
    };
    let rustc = Command::new("rustc")
        .arg("--version")
        .output()
        .ok()
        .filter(|output| output.status.success())
        .map(|output| String::from_utf8_lossy(&output.stdout).trim().to_string())
        .unwrap_or_else(|| "rustc-version-unavailable".to_string());
    println!(
        concat!(
            "FlipFlop Rust search benchmark: {}, warmups={}, samples={}\n",
            "metadata: profile=release feature=search-stats package={} rustc={} os={} arch={}\n",
            "node definition: one negamax entry, including TT/draw/terminal/timeout entries; ",
            "NPS uses all iterative-deepening nodes divided by full best_move elapsed time; ",
            "the one root fallback heuristic is counted separately as root_evals; ",
            "generation counters include current-side lists and opponent lists made by evaluation"
        ),
        mode_label,
        config.warmups,
        config.samples,
        env!("CARGO_PKG_VERSION"),
        rustc,
        env::consts::OS,
        env::consts::ARCH,
    );

    for position in positions() {
        for _ in 0..config.warmups {
            std::hint::black_box(best_move(
                &position.board,
                position.history.clone(),
                &limits(config.mode),
            ));
        }

        let mut results = Vec::with_capacity(config.samples);
        for _ in 0..config.samples {
            results.push(best_move(
                &position.board,
                position.history.clone(),
                &limits(config.mode),
            ));
        }
        print_summary(&position, &mut results);
    }
}

fn print_summary(position: &Position, results: &mut [SearchResult]) {
    results.sort_by(|a, b| a.stats.nps(a.elapsed).total_cmp(&b.stats.nps(b.elapsed)));
    let median = &results[results.len() / 2];
    let first = &results[0];
    let last = &results[results.len() - 1];
    let min_nodes = results.iter().map(|r| r.nodes).min().unwrap();
    let max_nodes = results.iter().map(|r| r.nodes).max().unwrap();
    let min_depth = results.iter().map(|r| r.depth).min().unwrap();
    let max_depth = results.iter().map(|r| r.depth).max().unwrap();
    println!(
        concat!(
            "{}: median={:.0} nps range={:.0}..{:.0} nodes={}..{} depth={}..{} ",
            "result={}/{}@d{} elapsed={:.3}s avg_legal={:.2} max_legal={} ",
            "gen_lists={} gen_moves={} evals=leaf:{} root:{} children={} beta={}/first:{} ",
            "tt=probes:{} hits:{} cutoffs:{} stores:{} replacements:{} ",
            "lmr=reductions:{} researches:{} ",
            "order=killer:{} history:{} cutoffs:killer:{} history:{} ",
            "pvs=null:{} research:{} aspiration=research:{} low:{} high:{} ",
            "timers=movegen:{:.3}ms eval:{:.3}ms"
        ),
        position.name,
        median.stats.nps(median.elapsed),
        first.stats.nps(first.elapsed),
        last.stats.nps(last.elapsed),
        min_nodes,
        max_nodes,
        min_depth,
        max_depth,
        move_string(median.best, position.board.n),
        median.value,
        median.depth,
        median.elapsed.as_secs_f64(),
        median.stats.average_legal_moves(),
        median.stats.max_legal_moves,
        median.stats.generated_move_lists,
        median.stats.generated_moves,
        median.stats.leaf_evals,
        median.stats.root_evals,
        median.stats.children_searched,
        median.stats.beta_cutoffs,
        median.stats.first_move_beta_cutoffs,
        median.stats.tt_probes,
        median.stats.tt_hits,
        median.stats.tt_cutoffs,
        median.stats.tt_stores,
        median.stats.tt_replacements,
        median.stats.lmr_reductions,
        median.stats.lmr_researches,
        median.stats.killer_moves_ordered,
        median.stats.history_moves_ordered,
        median.stats.killer_cutoffs,
        median.stats.history_cutoffs,
        median.stats.pvs_null_window_searches,
        median.stats.pvs_researches,
        median.stats.aspiration_researches,
        median.stats.aspiration_fail_low,
        median.stats.aspiration_fail_high,
        median.stats.movegen_ns as f64 / 1_000_000.0,
        median.stats.eval_ns as f64 / 1_000_000.0,
    );
}
