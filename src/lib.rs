use serde::Deserialize;
use std::collections::{BTreeMap, BTreeSet};
use std::path::Path;

pub const REGISTERS: usize = 48;
pub const MAX_STEPS: usize = 4096;
pub const MAX_BYTES: usize = 131072;
pub const MAX_VALUE: u64 = 1_000_000_000_000_000_000;
pub type Result<T> = std::result::Result<T, Box<dyn std::error::Error>>;
pub type Program = Vec<Instruction>;
pub type Programs = BTreeMap<String, Program>;

#[derive(Debug, Clone, Copy, PartialEq, Eq, serde::Serialize, Deserialize)]
pub struct Instruction(pub char, pub usize, pub usize, pub usize);

#[derive(Debug, Clone)]
pub struct Puzzle {
    pub id: String,
    pub starting_values: Vec<u64>,
    pub targets: Vec<u64>,
    pub value_limit: u64,
    pub registers: usize,
}

impl Puzzle {
    pub fn check(&self) -> Result<()> {
        if self.id.is_empty()
            || self.registers != REGISTERS
            || self.starting_values.is_empty()
            || self.starting_values.len() > self.registers
            || !(1..=MAX_VALUE).contains(&self.value_limit)
            || self.starting_values.iter().chain(&self.targets)
                .any(|&v| v == 0 || v > self.value_limit)
        {
            return Err(format!("{}: invalid puzzle", self.id).into());
        }
        Ok(())
    }
}

pub fn evaluate(p: &Puzzle, program: &[Instruction]) -> Result<usize> {
    p.check()?;
    if program.len() > MAX_STEPS {
        return Err(format!("{}: too many instructions", p.id).into());
    }
    let mut registers = [None; REGISTERS];
    for (i, &value) in p.starting_values.iter().enumerate() {
        registers[i] = Some(value);
    }
    let mut missing: BTreeSet<_> = p.targets.iter().copied().collect();
    for value in &p.starting_values {
        missing.remove(value);
    }
    for (step, &Instruction(op, a, b, dst)) in program.iter().enumerate() {
        let fail = |reason: &str| format!("{}: instruction {}: {}", p.id, step + 1, reason);
        if a >= REGISTERS || b >= REGISTERS || dst >= REGISTERS {
            return Err(fail("register out of range").into());
        }
        let x = registers[a].ok_or_else(|| fail("undefined source"))? as u128;
        let y = registers[b].ok_or_else(|| fail("undefined source"))? as u128;
        let value = match op {
            '+' => x + y,
            '-' if x > y => x - y,
            '*' => x * y,
            '/' if y != 0 && x % y == 0 => x / y,
            _ => return Err(fail("illegal operation").into()),
        };
        if value == 0 || value > p.value_limit as u128 {
            return Err(fail("result outside value limit").into());
        }
        let value = value as u64;
        registers[dst] = Some(value);
        missing.remove(&value);
    }
    if !missing.is_empty() {
        return Err(format!("{}: {} missing targets", p.id, missing.len()).into());
    }
    Ok(program.len())
}

#[derive(Deserialize)]
struct PuzzleRow {
    id: String,
    starting_values: String,
    targets: String,
    value_limit: u64,
    registers: usize,
}

pub fn read_puzzles(path: impl AsRef<Path>) -> Result<Vec<Puzzle>> {
    let mut reader = csv::Reader::from_path(path)?;
    let mut seen = BTreeSet::new();
    let mut puzzles = Vec::new();
    for row in reader.deserialize::<PuzzleRow>() {
        let row = row?;
        let p = Puzzle {
            id: row.id,
            starting_values: serde_json::from_str(&row.starting_values)?,
            targets: serde_json::from_str(&row.targets)?,
            value_limit: row.value_limit,
            registers: row.registers,
        };
        p.check()?;
        if !seen.insert(p.id.clone()) {
            return Err(format!("duplicate puzzle {}", p.id).into());
        }
        puzzles.push(p);
    }
    if puzzles.is_empty() {
        return Err("empty puzzle file".into());
    }
    Ok(puzzles)
}

pub fn read_programs(path: impl AsRef<Path>) -> Result<Programs> {
    let mut reader = csv::Reader::from_path(path)?;
    if reader.headers()?.iter().collect::<Vec<_>>() != vec!["id", "program"] {
        return Err("expected CSV header id,program".into());
    }
    let mut programs = Programs::new();
    for row in reader.records() {
        let row = row?;
        let id = &row[0];
        let raw = &row[1];
        if id.is_empty() || raw.len() > MAX_BYTES {
            return Err(format!("{id}: invalid program cell").into());
        }
        let program = serde_json::from_str(raw)?;
        if programs.insert(id.to_owned(), program).is_some() {
            return Err(format!("duplicate program {id}").into());
        }
    }
    Ok(programs)
}

pub fn score(puzzles: &[Puzzle], programs: &Programs) -> Result<usize> {
    if programs.len() != puzzles.len() {
        return Err("submission and puzzle counts differ".into());
    }
    let mut total = 0;
    for p in puzzles {
        let program = programs.get(&p.id).ok_or_else(|| format!("missing {}", p.id))?;
        total += evaluate(p, program)?;
    }
    Ok(total)
}

pub fn require_scored_ids(puzzles: &[Puzzle]) -> Result<()> {
    let ids: BTreeSet<_> = puzzles.iter().map(|p| p.id.clone()).collect();
    let expected: BTreeSet<_> = (1..=1000).map(|i| format!("scored_{i:04}")).collect();
    if ids != expected || puzzles.len() != 1000 {
        return Err("expected all 1000 scored puzzle IDs".into());
    }
    Ok(())
}

pub fn merge_best(puzzles: &[Puzzle], a: &Programs, b: &Programs) -> Result<Programs> {
    score(puzzles, a)?;
    score(puzzles, b)?;
    Ok(puzzles.iter().map(|p| {
        let first = &a[&p.id];
        let second = &b[&p.id];
        (p.id.clone(), if second.len() < first.len() { second.clone() } else { first.clone() })
    }).collect())
}

pub fn write_programs(path: impl AsRef<Path>, puzzles: &[Puzzle], programs: &Programs) -> Result<()> {
    score(puzzles, programs)?;
    let mut rows = Vec::with_capacity(puzzles.len());
    for p in puzzles {
        let raw = serde_json::to_string(&programs[&p.id])?;
        if raw.len() > MAX_BYTES {
            return Err(format!("{}: program cell too large", p.id).into());
        }
        rows.push((&p.id, raw));
    }
    let file = std::fs::OpenOptions::new().write(true).create_new(true).open(path)?;
    let mut writer = csv::Writer::from_writer(file);
    writer.write_record(["id", "program"])?;
    for (id, raw) in rows {
        writer.write_record([id.as_str(), raw.as_str()])?;
    }
    writer.flush()?;
    Ok(())
}

#[cfg(test)]
mod tests {
    use super::*;

    fn puzzle(targets: Vec<u64>) -> Puzzle {
        Puzzle {
            id: "toy".into(),
            starting_values: vec![3],
            targets,
            value_limit: 100,
            registers: 48,
        }
    }

    #[test]
    fn read_before_write_and_persistent_coverage() {
        let program = [Instruction('+', 0, 0, 0), Instruction('*', 0, 0, 0)];
        assert_eq!(evaluate(&puzzle(vec![3, 6, 36]), &program).unwrap(), 2);
    }

    #[test]
    fn rejects_invalid_operations_and_trailing_steps() {
        for instruction in [
            Instruction('-', 0, 0, 0),
            Instruction('+', 0, 1, 0),
            Instruction('+', 0, 0, 48),
            Instruction('?', 0, 0, 0),
        ] {
            assert!(evaluate(&puzzle(vec![3]), &[instruction]).is_err());
        }
        assert!(evaluate(&puzzle(vec![3]), &[Instruction('+', 0, 0, 1), Instruction('/', 0, 1, 0)]).is_err());
        assert!(evaluate(&puzzle(vec![4]), &[]).is_err());
        assert!(evaluate(&puzzle(vec![3]), &vec![Instruction('/', 0, 0, 1); 4097]).is_err());
    }

    #[test]
    fn multiplication_cannot_overflow_before_limit_check() {
        let mut p = puzzle(vec![3]);
        p.starting_values.push(MAX_VALUE);
        p.value_limit = MAX_VALUE;
        assert!(evaluate(&p, &[Instruction('*', 1, 1, 1)]).is_err());
    }

    #[test]
    fn division_and_instruction_json() {
        let program: Program = serde_json::from_str(r#"[["/",0,0,1],["+",0,1,2]]"#).unwrap();
        assert_eq!(evaluate(&puzzle(vec![1, 4]), &program).unwrap(), 2);
        assert_eq!(serde_json::to_string(&program).unwrap(), r#"[["/",0,0,1],["+",0,1,2]]"#);
    }

    #[test]
    fn merge_preserves_best_valid_program() {
        let p = puzzle(vec![6]);
        let a = Programs::from([(p.id.clone(), vec![Instruction('+', 0, 0, 1)])]);
        let b = Programs::from([(p.id.clone(), vec![Instruction('/', 0, 0, 2), Instruction('+', 0, 0, 1)])]);
        assert_eq!(merge_best(&[p], &a, &b).unwrap(), a);
    }
}
