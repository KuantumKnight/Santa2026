use santa2026::{merge_best, read_programs, read_puzzles, require_scored_ids, score, write_programs, Result};

fn run() -> Result<()> {
    let args: Vec<String> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [command, puzzles, submission] if command == "validate" || command == "validate-scored" => {
            let puzzles = read_puzzles(puzzles)?;
            if command == "validate-scored" {
                require_scored_ids(&puzzles)?;
            }
            let programs = read_programs(submission)?;
            println!("valid: {} puzzles; {} instructions", puzzles.len(), score(&puzzles, &programs)?);
        }
        [command, puzzles, first, second, output] if command == "merge" => {
            let puzzles = read_puzzles(puzzles)?;
            let a = read_programs(first)?;
            let b = read_programs(second)?;
            let best = merge_best(&puzzles, &a, &b)?;
            let total = score(&puzzles, &best)?;
            let original = score(&puzzles, &a)?;
            write_programs(output, &puzzles, &best)?;
            println!("valid: {total} instructions; saved {} vs first input", original - total);
        }
        _ => return Err("usage: santa2026 validate|validate-scored PUZZLES.csv PROGRAMS.csv\n       santa2026 merge PUZZLES.csv FIRST.csv SECOND.csv OUTPUT.csv".into()),
    }
    Ok(())
}

fn main() {
    if let Err(err) = run() {
        eprintln!("error: {err}");
        std::process::exit(1);
    }
}
