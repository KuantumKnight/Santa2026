mod closure;
mod graph;
mod recipes;
mod search;

use santa2026::{
    Program, Programs, Puzzle, Result, evaluate, read_programs, read_puzzles, score, write_programs,
};
use serde::{Deserialize, Serialize};
use sha2::{Digest, Sha256};
use std::fs::{self, File, OpenOptions};
use std::io::{BufWriter, Write};
use std::path::{Path, PathBuf};
use std::sync::atomic::{AtomicUsize, Ordering};

const BUILD: &str = env!("SANTA_BUILD");
const USAGE: &str = "santa-search solve PUZZLES.csv RUN_DIR [--workers N] [--seed N] [--work N] [--shard INDEX/COUNT] [--operator mixed|construct|cone|cross|joint|joint-guided|closure|closure-pair|recipes] [--incumbent ORIGINAL.csv] [--family all|small|medium|large]\n       santa-search collect PUZZLES.csv OUTPUT.csv RUN_DIR...";

#[derive(Debug, Deserialize, Eq, PartialEq, Serialize)]
struct Manifest {
    input: String,
    build: String,
    seed: u64,
    work: usize,
    shard: (usize, usize),
    operator: String,
    family: String,
    #[serde(default)]
    incumbent: Option<String>,
}

#[derive(Deserialize, Serialize)]
struct Checkpoint {
    id: String,
    program: Program,
    trials: Vec<RunTrial>,
}

#[derive(Deserialize, Serialize)]
struct RunTrial {
    operator: String,
    saved: usize,
    micros: u64,
    #[serde(default)]
    baseline: bool,
}

fn digest(path: &Path) -> Result<String> {
    Ok(format!("{:x}", Sha256::digest(fs::read(path)?)))
}

fn atomic<T: Serialize>(path: &Path, value: &T) -> Result<()> {
    let serial = TEMP_ID.fetch_add(1, Ordering::Relaxed);
    let tmp = path.with_extension(format!("{}.{}.tmp", std::process::id(), serial));
    let file = OpenOptions::new().write(true).create_new(true).open(&tmp)?;
    let result = (|| -> Result<()> {
        let mut writer = BufWriter::new(file);
        serde_json::to_writer(&mut writer, value)?;
        writer.flush()?;
        writer.get_ref().sync_all()?;
        match fs::hard_link(&tmp, path) {
            Ok(()) => File::open(path.parent().unwrap_or(Path::new(".")))?.sync_all()?,
            Err(err) if err.kind() == std::io::ErrorKind::AlreadyExists => (),
            Err(err) => return Err(err.into()),
        }
        Ok(())
    })();
    fs::remove_file(tmp)?;
    result
}

static TEMP_ID: AtomicUsize = AtomicUsize::new(0);

fn load<T: serde::de::DeserializeOwned>(path: &Path) -> Result<T> {
    Ok(serde_json::from_reader(std::io::BufReader::new(
        File::open(path)?,
    ))?)
}

fn mix_seed(seed: u64, input: &str) -> u64 {
    let mut hash = Sha256::new();
    hash.update(seed.to_le_bytes());
    hash.update(input);
    u64::from_le_bytes(hash.finalize()[..8].try_into().unwrap())
}

fn solve_one(
    puzzle: &Puzzle,
    path: &Path,
    manifest: &Manifest,
    operator: &'static str,
    incumbent: Option<&Program>,
) -> Result<()> {
    if !path.exists() {
        let outcome = search::solve(
            puzzle,
            mix_seed(manifest.seed, &puzzle.id),
            manifest.work,
            operator,
            incumbent,
        );
        let program = outcome
            .program
            .ok_or_else(|| format!("{}: no valid program within the budget", puzzle.id))?;
        evaluate(puzzle, &program)?;
        let trials = outcome
            .trials
            .into_iter()
            .map(|trial| RunTrial {
                operator: trial.operator.into(),
                saved: trial.saved,
                micros: trial.micros,
                baseline: trial.baseline,
            })
            .collect();
        atomic(
            path,
            &Checkpoint {
                id: puzzle.id.clone(),
                program,
                trials,
            },
        )?;
    }
    let saved: Checkpoint = load(path)?;
    if saved.id != puzzle.id {
        return Err(format!("{}: checkpoint ID mismatch", puzzle.id).into());
    }
    evaluate(puzzle, &saved.program)?;
    Ok(())
}

fn family(puzzle: &Puzzle) -> &'static str {
    match puzzle.targets.len() {
        0..=11 => "small",
        12..=23 => "medium",
        _ => "large",
    }
}

fn solve(puzzles_path: &Path, run: &Path, args: &[String]) -> Result<()> {
    let mut workers = 8usize;
    let mut seed = 0u64;
    let mut work = 8usize;
    let mut shard = (0usize, 1usize);
    let mut operator = "mixed";
    let mut selected_family = "all";
    let mut incumbent_path = None;
    for pair in args.chunks(2) {
        let [key, value] = pair else {
            return Err(USAGE.into());
        };
        match key.as_str() {
            "--workers" => workers = value.parse()?,
            "--seed" => seed = value.parse()?,
            "--work" => work = value.parse()?,
            "--shard" => {
                let (index, count) = value.split_once('/').ok_or(USAGE)?;
                shard = (index.parse()?, count.parse()?);
            }
            "--family" if ["all", "small", "medium", "large"].contains(&value.as_str()) => {
                selected_family = value;
            }
            "--incumbent" => incumbent_path = Some(Path::new(value)),
            "--operator" => {
                operator = match value.as_str() {
                    "mixed" => "mixed",
                    "construct" => "construct",
                    "cone" => "cone",
                    "cross" => "cross",
                    "joint" => "joint",
                    "joint-guided" => "joint-guided",
                    "closure" => "closure",
                    "closure-pair" => "closure-pair",
                    "recipes" => "recipes",
                    _ => return Err(USAGE.into()),
                }
            }
            _ => return Err(USAGE.into()),
        }
    }
    if workers == 0 || work == 0 || shard.0 >= shard.1 {
        return Err(
            "workers and work must be positive and shard index must be below shard count".into(),
        );
    }
    if operator == "closure-pair" && incumbent_path.is_none() {
        return Err("closure-pair requires --incumbent ORIGINAL.csv".into());
    }
    let puzzles = read_puzzles(puzzles_path)?;
    let input = digest(puzzles_path)?;
    let incumbent = incumbent_path.map(read_programs).transpose()?;
    if let Some(programs) = &incumbent {
        score(&puzzles, programs)?;
    }
    fs::create_dir_all(run)?;
    let manifest_path = run.join("manifest.json");
    let manifest = Manifest {
        input,
        build: BUILD.into(),
        seed,
        work,
        shard,
        operator: operator.into(),
        family: selected_family.into(),
        incumbent: incumbent_path.map(digest).transpose()?,
    };
    atomic(&manifest_path, &manifest)?;
    if load::<Manifest>(&manifest_path)? != manifest {
        return Err("run directory has a different input, build, or search configuration".into());
    }
    let jobs: Vec<_> = puzzles
        .iter()
        .enumerate()
        .filter(|(i, puzzle)| {
            i % shard.1 == shard.0
                && (selected_family == "all" || family(puzzle) == selected_family)
        })
        .collect();
    if jobs.is_empty() {
        return Err("shard has no puzzles".into());
    }
    let cursor = AtomicUsize::new(0);
    let failures = std::thread::scope(|scope| {
        let threads: Vec<_> = (0..workers.min(jobs.len()))
            .map(|_| {
                scope.spawn(|| {
                    let mut failures = Vec::new();
                    while let Some(&(index, puzzle)) =
                        jobs.get(cursor.fetch_add(1, Ordering::Relaxed))
                    {
                        let path = run.join(format!("{index:05}.json"));
                        if let Err(err) = solve_one(
                            puzzle,
                            &path,
                            &manifest,
                            operator,
                            incumbent
                                .as_ref()
                                .and_then(|programs| programs.get(&puzzle.id)),
                        ) {
                            failures.push(format!("{}: {err}", puzzle.id));
                        }
                    }
                    failures
                })
            })
            .collect();
        threads
            .into_iter()
            .flat_map(|thread| thread.join().unwrap())
            .collect::<Vec<_>>()
    });
    if !failures.is_empty() {
        return Err(failures.join("\n").into());
    }
    println!("Completed {} puzzles in {}", jobs.len(), run.display());
    Ok(())
}

fn collect(puzzles_path: &Path, output: &Path, runs: &[String]) -> Result<()> {
    let puzzles = read_puzzles(puzzles_path)?;
    let hash = digest(puzzles_path)?;
    let mut programs = Programs::new();
    for run in runs {
        let run = PathBuf::from(run);
        let manifest: Manifest = load(&run.join("manifest.json"))?;
        if manifest.input != hash || manifest.shard.0 >= manifest.shard.1 {
            return Err(format!("{}: checkpoint input or shard mismatch", run.display()).into());
        }
        for (index, puzzle) in puzzles.iter().enumerate().filter(|(i, puzzle)| {
            i % manifest.shard.1 == manifest.shard.0
                && (manifest.family == "all" || family(puzzle) == manifest.family)
        }) {
            let path = run.join(format!("{index:05}.json"));
            let checkpoint: Checkpoint = match load(&path) {
                Ok(checkpoint) => checkpoint,
                Err(err)
                    if err
                        .downcast_ref::<std::io::Error>()
                        .is_some_and(|err| err.kind() == std::io::ErrorKind::NotFound) =>
                {
                    continue;
                }
                Err(err) => return Err(err),
            };
            if checkpoint.id != puzzle.id {
                return Err(format!("{}: checkpoint ID mismatch", path.display()).into());
            }
            evaluate(puzzle, &checkpoint.program)?;
            if programs.get(&puzzle.id).is_none_or(|old| {
                let key =
                    |program: &Program| (program.len(), serde_json::to_string(program).unwrap());
                key(&checkpoint.program) < key(old)
            }) {
                programs.insert(puzzle.id.clone(), checkpoint.program);
            }
        }
    }
    let total = score(&puzzles, &programs)?;
    let tmp = output.with_extension(format!("{}.pending", std::process::id()));
    write_programs(&tmp, &puzzles, &programs)?;
    let result = (|| -> Result<()> {
        if score(&puzzles, &read_programs(&tmp)?)? != total {
            return Err("CSV round-trip changed the score".into());
        }
        File::open(&tmp)?.sync_all()?;
        fs::hard_link(&tmp, output)?;
        Ok(())
    })();
    fs::remove_file(tmp)?;
    result?;
    println!("Valid {} puzzles, {total} instructions", puzzles.len());
    Ok(())
}

fn main() -> Result<()> {
    let args: Vec<_> = std::env::args().skip(1).collect();
    match args.as_slice() {
        [cmd, puzzles, run, opts @ ..] if cmd == "solve" => {
            solve(Path::new(puzzles), Path::new(run), opts)
        }
        [cmd, puzzles, output, runs @ ..] if cmd == "collect" && !runs.is_empty() => {
            collect(Path::new(puzzles), Path::new(output), runs)
        }
        _ => Err(USAGE.into()),
    }
}

#[cfg(test)]
mod tests;
