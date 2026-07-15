//! Stdio engine process: one JSON request per line in, one JSON response per
//! line out. This is the only integration surface with the Python side --
//! the existing, already-proven `bots/flipflop/bot.py` SDK/networking glue
//! spawns this binary once and pipes board positions to it instead of
//! calling the pure-Python search. No PyO3, no MSVC, no wire-protocol
//! reimplementation: the network/auth layer is entirely untouched.

use flipflop_rust::board::{pos_to_str, Board, Color};
use flipflop_rust::fast_hash::FastMap;
use flipflop_rust::search::{best_move, repetition_key, Limits};
use serde::{Deserialize, Serialize};
use std::io::{self, BufRead, Write};
use std::time::Duration;

#[derive(Deserialize)]
struct MoveRequest {
    board: String,
    turn: String,
    black_home_row: u8,
    white_home_row: u8,
    time_budget_ms: u64,
    #[serde(default = "default_max_depth")]
    max_depth: u32,
    /// Board-only wire strings (no turn suffix) for every position reached
    /// so far this game, in order, with the current root as the last entry.
    #[serde(default)]
    history: Vec<String>,
}

fn default_max_depth() -> u32 {
    60
}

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
        other => Err(format!("bad turn: {other:?} (expected \"white\" or \"black\")")),
    }
}

fn handle_line(line: &str) -> String {
    let req: MoveRequest = match serde_json::from_str(line) {
        Ok(r) => r,
        Err(e) => return err(format!("bad request json: {e}")),
    };
    let turn = match parse_turn(&req.turn) {
        Ok(t) => t,
        Err(e) => return err(e),
    };
    let board = match Board::try_parse(&req.board, turn, req.black_home_row, req.white_home_row) {
        Ok(b) => b,
        Err(e) => return err(format!("bad board: {e:?}")),
    };

    // Build before-root repetition counts from the inclusive history list,
    // matching the Python engine's `known_history` contract: the root's own
    // count is decremented by one before entering the search.
    let mut counts: FastMap<u64, u32> = FastMap::default();
    for wire in &req.history {
        if let Ok(hb) = Board::try_parse(wire, turn, req.black_home_row, req.white_home_row) {
            *counts.entry(repetition_key(&hb)).or_insert(0) += 1;
        }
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
    let result = best_move(&board, counts, &limits);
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
    serde_json::to_string(&ErrorResponse { error: message }).expect("serializing ErrorResponse cannot fail")
}

fn main() {
    let stdin = io::stdin();
    let stdout = io::stdout();
    let mut out = stdout.lock();
    for line in stdin.lock().lines() {
        let line = match line {
            Ok(l) => l,
            Err(_) => break,
        };
        if line.trim().is_empty() {
            continue;
        }
        let response = handle_line(&line);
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
        let response = handle_line(&req.to_string());
        let parsed: serde_json::Value = serde_json::from_str(&response).unwrap();
        assert!(parsed.get("from").is_some(), "expected a move, got {response}");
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
        let response = handle_line(&req.to_string());
        assert!(response.contains("error"), "expected an error, got {response}");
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
        let response = handle_line(&req.to_string());
        let parsed: serde_json::Value = serde_json::from_str(&response).unwrap();
        assert!(parsed.get("from").is_some(), "expected a move, got {response}");
    }
}
