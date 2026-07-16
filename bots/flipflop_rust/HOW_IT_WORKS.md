# How the FlipFlop Rust Bot Works

This is the competition bot in `bots/flipflop_rust`. Python handles the Game Arena SDK and game bookkeeping; Rust performs the time-critical move search.

## What is the bot built on?

The bot is a classical game-tree engine, similar in structure to a chess engine. It is built on these layers:

```mermaid
flowchart BT
    A["Bitboard position and legal move generator"] --> B["FlipFlop evaluation function"]
    B --> C["Negamax + alpha-beta pruning"]
    C --> D["PVS, aspiration windows and move ordering"]
    D --> E["Transposition table and repetition-aware keys"]
    E --> F["Iterative deepening with deadline control"]
    F --> G["Persistent four-thread root search"]
```

- **Negamax** is the main search algorithm. It is a compact form of minimax: the bot assumes both players choose their strongest moves and negates the opponent's score when returning up the tree.
- **Alpha-beta pruning** skips branches that cannot improve the result. This is the engine's main source of search efficiency.
- **Iterative deepening** searches depth 1, then 2, then 3, and so on. When time expires, the bot returns the result from the last fully completed depth.
- **Transposition table (TT)** is a bounded cache of previously searched positions. It stores the position key, search depth, score, bound type, best move, and generation. A matching entry can improve move ordering or avoid repeating a subtree.
- **Principal Variation Search (PVS)** searches the expected best move exactly and tests later moves with cheaper narrow windows. A move that may beat the current best is re-searched exactly.
- **Aspiration windows** begin a new depth near the previous score instead of using the widest possible alpha-beta window.
- **Move-ordering heuristics** put promising moves first: TT move, captures and goal moves, killer moves, and history-scored quiet moves. Better ordering creates earlier alpha-beta cutoffs.
- **Late Move Reductions (LMR)** initially search low-priority quiet moves at reduced depth, with a deeper re-search when necessary.
- **FlipFlop evaluation** scores goal attacks, defense, mobility, useful destinations, post-flip readiness, material, and distance to the target goal.
- **Four-thread root parallelism** searches different root candidates concurrently using persistent workers. It is an optimization around the same negamax engine, not a different decision algorithm.

So the shortest description is: **a Rust bitboard engine built on iterative-deepening negamax, alpha-beta/PVS, a repetition-safe transposition table, competition move ordering, and opt-in four-thread root parallelism.**

## Overall flow

```mermaid
flowchart LR
    A["Game Arena server"] --> B["bot.py<br/>Python SDK adapter"]
    B -->|"board, history, clock, threads<br/>JSON over persistent stdin"| C["flipflop_engine.exe<br/>Rust engine"]
    C --> D["Parse and validate board"]
    D --> E["Generate legal moves"]
    E --> F["Iterative-deepening search"]
    F --> G["Best fully completed move"]
    G -->|"JSON response"| B
    B --> A
```

`bot.py` keeps one Rust subprocess alive for the match. This avoids starting a new process for every turn. It also tracks board history, repetition, captures, and the server's authoritative state.

## Board and move generation

The Rust board uses four 32-bit bitboards:

- White plus pieces
- White cross pieces
- Black plus pieces
- Black cross pieces

This fits both 3x3 and 5x5 boards in small, copyable values. Plus pieces slide orthogonally, cross pieces slide diagonally, and every moved piece flips its face.

Legal moves are stored in a fixed `[Move; 40]` buffer. Search therefore avoids allocating a new `Vec` at millions of nodes. Forced goal recaptures also use a direct specialized generator.

## Search

```mermaid
flowchart TD
    A["Start with a legal fallback move"] --> B["Search depth 1"]
    B --> C["Search depth 2"]
    C --> D["Continue to deeper depths"]
    D --> E{"Iteration finished<br/>before deadline?"}
    E -->|Yes| F["Publish its best move"]
    F --> D
    E -->|No| G["Discard partial iteration"]
    G --> H["Return last fully completed result"]
```

The core algorithm is iterative-deepening negamax with alpha-beta pruning. Important enhancements include:

- Principal Variation Search (PVS): later moves are first tested with a narrow window.
- Aspiration windows: a new depth begins near the previous depth's score.
- Transposition table: previously searched positions can supply bounds or cutoffs.
- TT move ordering: a previously good move is searched first.
- Tactical ordering: captures and goal moves are prioritized.
- Killer moves: quiet moves that caused cutoffs at the same depth are remembered.
- History heuristic: repeatedly successful quiet moves receive a higher ordering score.
- Conservative Late Move Reductions: low-priority quiet moves may initially search at reduced depth.
- Repetition-aware keys: TT entries include the game state and repetition context.

Good ordering is often more valuable than raw NPS because early alpha-beta cutoffs prevent entire subtrees from being searched.

## Four-thread search

Set `SEARCH_THREADS=4` to enable the tested multicore configuration.

```mermaid
flowchart TD
    A["Order root moves"] --> B["Main thread searches PV move exactly"]
    B --> C["Persistent worker pool searches remaining moves"]
    C --> D["Worker 1"]
    C --> E["Worker 2"]
    C --> F["Worker 3"]
    D --> G["Null-window result"]
    E --> G
    F --> G
    G --> H{"Can it beat the current best?"}
    H -->|Yes| I["Main thread performs exact re-search"]
    H -->|No| J["Ignore the bound"]
    I --> K["Publish only after every required result completes"]
    J --> K
```

The main thread searches the expected best root move first. Persistent workers then search other root moves using independent search contexts and transposition tables. A worker's narrow-window result is treated only as a bound; any candidate that can change the answer receives an exact full-window re-search.

Parallel search is used only for sufficiently deep positions with enough legal root moves. Forced or shallow positions stay serial because thread coordination would cost more than it saves.

Four threads was the best stable choice on the Ryzen 7 5800H. Eight threads showed higher variance and sometimes completed less depth. The bot defaults to one thread unless `SEARCH_THREADS` is set.

## Evaluation

At non-terminal leaves, the engine compares both players using:

- Immediate goal attacks
- Goal defense
- Number of movable pieces
- Useful destinations
- Post-flip readiness
- Material
- Optimistic flip-alternating distance to the target goal

Goal-distance tables are precomputed for the game. Evaluation also reads piece ownership and occupancy directly from bitboards to avoid repeated square scans.

## Deadline and correctness safety

- A legal fallback move exists before deep search begins.
- An incomplete depth is never published.
- Workers share a cancellation signal and are joined safely.
- Threefold repetition and staleness draws are checked in serial and parallel paths.
- Null-window fail-low values are never mistaken for exact scores.
- The bounded TT verifies complete keys before using an entry.
- Rust behavior is differential-tested against the validated Python rules engine.

## Main optimizations

1. Rust release build with LTO, one codegen unit, and abort-on-panic.
2. Compact bitboard board representation.
3. Allocation-free legal-move buffers.
4. Precomputed movement rays and goal-distance information.
5. Persistent transposition cache across turns.
6. Alpha-beta enhancements that reduce the number of searched nodes.
7. Persistent four-worker root search for branching positions.
8. Bitboard-based evaluation fast paths.
9. Production search counters compile out unless the `search-stats` feature is enabled.

NPS alone does not measure playing strength. Parallel alpha-beta can search fewer total nodes yet finish a deeper iteration because better bounds prune more work. Completed depth, move quality, and deadline safety are the important competition metrics.

## Build and run

From `bots/flipflop_rust`:

```powershell
cargo build --release
$env:SEARCH_THREADS = "4"
python bot.py 5x5 practice
```

For ranked:

```powershell
python bot.py 5x5
```

`cargo build --release` creates `target/release/flipflop_engine.exe`. `bot.py` automatically uses that release binary. Rebuild it after changing Rust source code.

To return to deterministic single-thread search:

```powershell
$env:SEARCH_THREADS = "1"
```

## Important files

| File | Responsibility |
|---|---|
| `bot.py` | Game Arena SDK, environment configuration, history bookkeeping, and Rust subprocess |
| `src/main.rs` | JSON protocol boundary and persistent search cache |
| `src/board.rs` | Bitboard position, moves, parsing, and move application |
| `src/rules.rs` | Legal movement, captures, forced recaptures, and draws |
| `src/eval.rs` | FlipFlop-specific evaluation and goal-distance tables |
| `src/search.rs` | Iterative deepening, alpha-beta enhancements, TT, deadlines, and parallel workers |
| `examples/search_bench.rs` | Detailed search profiling |
| `examples/parallel_bench.rs` | Serial versus four-worker benchmark |
