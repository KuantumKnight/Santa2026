use super::*;
use crate::graph::{Op, Recipes, prune, schedule};
use santa2026::Instruction;
use std::collections::BTreeSet;

fn puzzle(starters: Vec<u64>, targets: Vec<u64>, limit: u64) -> Puzzle {
    Puzzle {
        id: "toy".into(),
        starting_values: starters,
        targets,
        value_limit: limit,
        registers: 48,
    }
}

fn independent_replay(puzzle: &Puzzle, program: &Program) -> bool {
    let mut tape: Vec<i128> = vec![0; 48];
    let mut seen = BTreeSet::new();
    for (slot, &value) in puzzle.starting_values.iter().enumerate() {
        tape[slot] = value.into();
        seen.insert(i128::from(value));
    }
    for &Instruction(op, a, b, out) in program {
        if a >= 48 || b >= 48 || out >= 48 || tape[a] == 0 || tape[b] == 0 {
            return false;
        }
        let (a, b) = (tape[a], tape[b]);
        let value = match op {
            '+' => a + b,
            '-' => a - b,
            '*' => a * b,
            '/' if a % b == 0 => a / b,
            _ => return false,
        };
        if value <= 0 || value > i128::from(puzzle.value_limit) {
            return false;
        }
        tape[out] = value;
        seen.insert(value);
    }
    puzzle
        .targets
        .iter()
        .all(|&value| seen.contains(&i128::from(value)))
}

fn tiny_optimum(puzzle: &Puzzle) -> usize {
    let mut states = BTreeSet::from([puzzle
        .starting_values
        .iter()
        .copied()
        .collect::<BTreeSet<_>>()]);
    for depth in 0..=5 {
        if states
            .iter()
            .any(|state| puzzle.targets.iter().all(|v| state.contains(v)))
        {
            return depth;
        }
        let mut next = BTreeSet::new();
        for state in &states {
            for &a in state {
                for &b in state {
                    for op in ['+', '-', '*', '/'] {
                        if let Some(value) = Op(op, a, b).value(puzzle.value_limit)
                            && !state.contains(&value)
                        {
                            let mut successor = state.clone();
                            successor.insert(value);
                            next.insert(successor);
                        }
                    }
                }
            }
        }
        states = next;
    }
    panic!("toy exceeds oracle depth");
}

#[test]
fn closure_drops_a_repeated_operand_only_when_no_target_needs_it() {
    let p = puzzle(vec![3, 4], vec![12], 20);
    let program = vec![Instruction('+', 0, 0, 2), Instruction('+', 2, 2, 2)];
    let shorter = crate::closure::improve(&p, &program, 2).unwrap();
    assert_eq!(shorter.len(), 1);
    assert!(independent_replay(&p, &shorter));
    let p = puzzle(vec![3, 4], vec![6, 12], 20);
    assert!(crate::closure::improve(&p, &program, 2).is_none());
}

#[test]
fn matches_tiny_oracle_and_reuses_intermediate() {
    for p in [
        puzzle(vec![3], vec![6, 36], 40),
        puzzle(vec![3, 5], vec![8, 13, 21], 25),
        puzzle(vec![6, 3], vec![2, 4, 8], 24),
    ] {
        let first = search::solve(&p, 19, 6, "mixed", None).program.unwrap();
        let second = search::solve(&p, 19, 6, "mixed", None).program.unwrap();
        assert_eq!(first, second);
        assert_eq!(first.len(), tiny_optimum(&p));
        assert!(independent_replay(&p, &first));
    }
}

#[test]
fn handles_large_values_and_occupied_initial_registers() {
    let mut p = puzzle(
        (10..58).collect(),
        vec![1, 7, 3331, 999_999_999_999_999_989],
        santa2026::MAX_VALUE,
    );
    p.targets.extend([14, 14, 55]);
    let program = search::solve(&p, 17, 5, "mixed", None).program.unwrap();
    assert!(independent_replay(&p, &program));
    assert_eq!(evaluate(&p, &program).unwrap(), program.len());
}

#[test]
fn rejects_cycles_and_checks_register_limit() {
    let p = puzzle(vec![2], vec![5], 10);
    assert!(prune(&p, &Recipes::from([(5, Op('-', 7, 2)), (7, Op('+', 5, 2))])).is_none());

    // The first instruction requires a free slot because every starter has a later use.
    for count in [47, 48] {
        let mut starters: Vec<u64> = (100..100 + count).collect();
        if count == 47 {
            starters.push(146);
        }
        let mut graph = Recipes::from([(1, Op('/', 100, 100)), (2, Op('+', 1, 1))]);
        let last = 99 + count;
        let mut acc = last + 2;
        graph.insert(acc, Op('+', last, 2));
        for value in 100..last {
            graph.insert(acc + value, Op('+', acc, value));
            acc += value;
        }
        let p = puzzle(starters, vec![acc], 10000);
        let graph = prune(&p, &graph).unwrap();
        let program = schedule(&p, &graph, 0);
        if count == 47 {
            assert!(independent_replay(&p, &program.unwrap()));
        } else {
            assert!(program.is_none());
        }
    }
}

#[test]
fn joint_search_improves_a_valid_incumbent_with_shared_outputs() {
    let p = puzzle(vec![3, 5], vec![8, 13, 21], 25);
    let baseline = vec![
        Instruction('+', 0, 1, 2),
        Instruction('+', 1, 2, 3),
        Instruction('+', 1, 3, 4),
        Instruction('+', 0, 4, 4),
    ];
    assert!(independent_replay(&p, &baseline));
    let result = search::solve(&p, 19, 4, "joint", Some(&baseline))
        .program
        .unwrap();
    assert!(independent_replay(&p, &result));
    assert_eq!(result.len(), tiny_optimum(&p));
}
