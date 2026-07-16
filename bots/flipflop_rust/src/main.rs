//! Stdio engine process: one JSON request per line in, one JSON response per
//! line out. This is the only integration surface with the Python side --
//! the existing, already-proven `bots/flipflop/bot.py` SDK/networking glue
//! spawns this binary once and pipes board positions to it instead of
//! calling the pure-Python search. No PyO3, no MSVC, no wire-protocol
//! reimplementation: the network/auth layer is entirely untouched.

use flipflop_rust::board::{pos_to_str, Board, Color};
use flipflop_rust::fast_hash::FastMap;
use flipflop_rust::search::{best_move_with_cache_threads, repetition_key, Limits, SearchCache};
use serde::{Deserialize, Serialize};
use std::io::{self, BufRead, Write};
use std::time::Duration;

#[derive(Deserialize)]
struct MoveRequest {
    board: String,
    turn: String,
    black_home_row: u8,
    white_home_row: u8,
    /// Plies since the last capture, maintained by the persistent Python
    /// adapter. Default keeps older standalone clients protocol-compatible.
    #[serde(default)]
    since_capture: u16,
    time_budget_ms: u64,
    #[serde(default = "default_max_depth")]
    max_depth: u32,
    /// Board-only wire strings (no turn suffix) for every position reached
    /// so far this game, in order, with the current root as the last entry.
    #[serde(default)]
    history: Vec<String>,
    /// Root worker count. One preserves the serial engine exactly.
    #[serde(default = "default_threads")]
    threads: usize,
}

fn default_max_depth() -> u32 {
    60
}

fn default_threads() -> usize { 1 }

#[derive(Serialize)]
struct MoveResponse {
    from: String,
    to: String,
    value: i32,
    depth: u32,
    nodes: u64,
    tt_hits: u64,
}

#[derive(Serialize)]
struct ErrorResponse {
    error: String,
}

fn parse_turn(s: &str) -> Result<Color, String> {
    match s {
        "white" => Ok(Color::White),
        "black" => Ok(Color::Black),
        other => Err(format!(
            "bad turn: {other:?} (expected \"white\" or \"black\")"
        )),
    }
}

fn handle_line(line: &str, cache: &mut SearchCache) -> String {
    let req: MoveRequest = match serde_json::from_str(line) {
        Ok(r) => r,
        Err(e) => return err(format!("bad request json: {e}")),
    };
    let turn = match parse_turn(&req.turn) {
        Ok(t) => t,
        Err(e) => return err(e),
    };
    let mut board = match Board::try_parse(&req.board, turn, req.black_home_row, req.white_home_row)
    {
        Ok(b) => b,
        Err(e) => return err(format!("bad board: {e:?}")),
    };
    board.since_capture = req.since_capture;

    // Build before-root repetition counts from the inclusive history list,
    // matching the Python engine's `known_history` contract: the root's own
    // count is decremented by one before entering the search.
    let mut counts = FastMap::default();
    for (index, wire) in req.history.iter().enumerate() {
        let hb = match Board::try_parse(wire, turn, req.black_home_row, req.white_home_row) {
            Ok(board) => board,
            Err(error) => return err(format!("bad history board at index {index}: {error:?}")),
        };
        if hb.n != board.n {
            return err(format!(
                "bad history board at index {index}: size {} does not match root size {}",
                hb.n, board.n
            ));
        }
        *counts.entry(repetition_key(&hb)).or_insert(0) += 1;
    }
    let root_key = repetition_key(&board);
    if let Some(c) = counts.get_mut(&root_key) {
        if *c > 0 {
            *c -= 1;
        }
    }

    let limits = Limits {
        time_budget: Duration::from_millis(req.time_budget_ms),
        max_depth: req.max_depth,
    };
    let result = best_move_with_cache_threads(&board, counts, &limits, cache, req.threads.max(1));
    match result.best {
        Some(m) => {
            let resp = MoveResponse {
                from: pos_to_str(m.from, board.n),
                to: pos_to_str(m.to, board.n),
                value: result.value,
                depth: result.depth,
                nodes: result.nodes,
                tt_hits: result.tt_hits,
            };
            serde_json::to_string(&resp).expect("serializing MoveResponse cannot fail")
        }
        None => err("no legal move from this position".to_string()),
    }
}

fn err(message: String) -> String {
    serde_json::to_string(&ErrorResponse { error: message })
        .expect("serializing ErrorResponse cannot fail")
}

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = stdout.lock();
    let mut cache = SearchCache::default();
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(l) => l,
            Err(_) => break,
        };
        if line.trim().is_empty() {
            continue;
        }
        let response = handle_line(&line, &mut cache);
        if writeln!(out, "{response}").is_err() || out.flush().is_err() {
            break;
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn handles_the_initial_position() {
        let req = serde_json::json!({
            "board": "aaaaa/ooooo/ooooo/ooooo/xxxxx",
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 200,
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        let parsed: serde_json::Value = serde_json::from_str(&response).unwrap();
        assert!(
            parsed.get("from").is_some(),
            "expected a move, got {response}"
        );
    }

    #[test]
    fn reports_malformed_board_as_an_error() {
        let req = serde_json::json!({
            "board": "not-a-board",
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 200,
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        assert!(
            response.contains("error"),
            "expected an error, got {response}"
        );
    }

    #[test]
    fn impossible_material_is_a_protocol_error_not_a_search_panic() {
        let req = serde_json::json!({
            "board": "xxxxx/xxxxx/ooooo/ooooo/aaaaa",
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 50,
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        assert!(response.contains("TooManyPieces"), "got {response}");
    }

    #[test]
    fn history_suppresses_a_third_repetition_to_a_draw_value() {
        // Feed the same root position twice in history (root inclusive as
        // the 3rd occurrence) -- the search should recognise the immediate
        // threefold and score accordingly rather than pretending it is fresh.
        let wire = "aaaaa/ooooo/ooooo/ooooo/xxxxx";
        let req = serde_json::json!({
            "board": wire,
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 200,
            "history": [wire, wire, wire],
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        let parsed: serde_json::Value = serde_json::from_str(&response).unwrap();
        assert!(
            parsed.get("from").is_some(),
            "expected a move, got {response}"
        );
        assert_eq!(parsed["value"], 0);
    }

    #[test]
    fn parallel_history_suppresses_a_third_repetition_at_the_root() {
        let wire = "aaaaa/ooooo/ooooo/ooooo/xxxxx";
        let req = serde_json::json!({
            "board": wire, "turn": "white", "black_home_row": 0,
            "white_home_row": 4, "time_budget_ms": 200,
            "threads": 4, "history": [wire, wire, wire],
        });
        let parsed: serde_json::Value = serde_json::from_str(
            &handle_line(&req.to_string(), &mut SearchCache::default())
        ).unwrap();
        assert!(parsed.get("from").is_some());
        assert_eq!(parsed["value"], 0);
    }

    #[test]
    fn threads_protocol_accepts_default_one_four_and_zero_policy() {
        for threads in [None, Some(1), Some(4), Some(0)] {
            let mut req = serde_json::json!({
                "board": "aaaaa/ooooo/ooooo/ooooo/xxxxx", "turn": "white",
                "black_home_row": 0, "white_home_row": 4,
                "time_budget_ms": 20, "max_depth": 2,
            });
            if let Some(value) = threads { req["threads"] = value.into(); }
            let parsed: serde_json::Value = serde_json::from_str(
                &handle_line(&req.to_string(), &mut SearchCache::default())
            ).unwrap();
            assert!(parsed.get("from").is_some(), "threads={threads:?}: {parsed}");
        }
    }

    #[test]
    fn threads_protocol_rejects_invalid_type() {
        let req = serde_json::json!({
            "board": "aaaaa/ooooo/ooooo/ooooo/xxxxx", "turn": "white",
            "black_home_row": 0, "white_home_row": 4,
            "time_budget_ms": 20, "threads": "four",
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        assert!(response.contains("bad request json"), "{response}");
    }

    #[test]
    fn since_capture_is_applied_and_defaults_for_old_clients() {
        let wire = "aaaaa/ooooo/ooooo/ooooo/xxxxx";
        let stale = serde_json::json!({
            "board": wire,
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "since_capture": 50,
            "time_budget_ms": 50,
        });
        let parsed: serde_json::Value =
            serde_json::from_str(&handle_line(&stale.to_string(), &mut SearchCache::default())).unwrap();
        assert_eq!(parsed["value"], 0);

        let old_client = serde_json::json!({
            "board": wire,
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 50,
            "max_depth": 1,
        });
        let parsed: serde_json::Value =
            serde_json::from_str(&handle_line(&old_client.to_string(), &mut SearchCache::default())).unwrap();
        assert!(parsed.get("from").is_some());
    }

    #[test]
    fn malformed_history_is_rejected() {
        let req = serde_json::json!({
            "board": "aaaaa/ooooo/ooooo/ooooo/xxxxx",
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 50,
            "history": ["not-a-board"],
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        assert!(response.contains("bad history board"), "got {response}");
    }

    #[test]
    fn mixed_size_history_is_rejected() {
        let req = serde_json::json!({
            "board": "aaaaa/ooooo/ooooo/ooooo/xxxxx",
            "turn": "white",
            "black_home_row": 0,
            "white_home_row": 4,
            "time_budget_ms": 50,
            "history": ["aaa/ooo/xxx"],
        });
        let response = handle_line(&req.to_string(), &mut SearchCache::default());
        assert!(
            response.contains("does not match root size"),
            "got {response}"
        );
    }
}
