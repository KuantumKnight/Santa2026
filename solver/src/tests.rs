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

#[test]
fn recipes_mode_improves_verified_fork_examples_and_keeps_the_incumbent() {
    let cases = [
        (
            puzzle(vec![9, 24, 47], vec![657], 1_000_000),
            vec![
                Instruction('+', 1, 2, 3),
                Instruction('*', 0, 3, 4),
                Instruction('+', 0, 0, 5),
                Instruction('+', 4, 5, 6),
            ],
        ),
        (
            puzzle(vec![23, 61, 66], vec![3942], 1_000_000),
            vec![
                Instruction('/', 0, 0, 3),
                Instruction('-', 2, 3, 4),
                Instruction('*', 4, 1, 5),
                Instruction('-', 5, 0, 6),
            ],
        ),
    ];
    for (p, incumbent) in cases {
        assert!(independent_replay(&p, &incumbent));
        let result = search::solve(&p, 19, 3, "recipes", Some(&incumbent));
        assert!(
            result
                .trials
                .iter()
                .all(|t| t.operator == "recipes" && !t.baseline)
        );
        assert_eq!(result.trials.iter().map(|t| t.saved).sum::<usize>(), 1);
        let program = result.program.unwrap();
        assert_eq!(program.len(), 3);
        assert!(independent_replay(&p, &program));
        let rerun = search::solve(&p, 19, 3, "recipes", Some(&program));
        assert_eq!(rerun.program.as_ref(), Some(&program));
        assert_eq!(rerun.trials.iter().map(|t| t.saved).sum::<usize>(), 0);
    }
}

#[test]
fn only_common_unseeded_constructor_trials_are_baselines() {
    let p = puzzle(vec![3, 5], vec![8], 25);
    let incumbent = vec![Instruction('+', 0, 1, 2)];
    for operator in ["mixed", "construct", "cone", "cross"] {
        let unseeded = search::solve(&p, 19, 2, operator, None);
        assert!(unseeded.trials[0].baseline, "{operator}");
        assert!(!unseeded.trials[1].baseline, "{operator}");
        let seeded = search::solve(&p, 19, 2, operator, Some(&incumbent));
        assert!(seeded.trials.iter().all(|t| !t.baseline), "{operator}");
    }
    for operator in [
        "closure",
        "closure-pair",
        "joint",
        "joint-guided",
        "recipes",
    ] {
        let outcome = search::solve(&p, 19, 2, operator, Some(&incumbent));
        assert!(outcome.trials.iter().all(|t| !t.baseline), "{operator}");
        assert_eq!(outcome.program, Some(incumbent.clone()), "{operator}");
    }
}

#[test]
fn legacy_checkpoint_trials_still_deserialize() {
    let checkpoint: Checkpoint = serde_json::from_str(
        r#"{"id":"toy","program":[["+",0,1,2]],"trials":[{"operator":"closure","saved":1,"micros":1000}]}"#,
    )
    .unwrap();
    assert_eq!(checkpoint.trials.len(), 1);
    assert!(!checkpoint.trials[0].baseline);
}

#[test]
fn coordinated_cli_requires_an_incumbent_before_creating_a_run() {
    let result = solve(
        Path::new("missing-puzzles.csv"),
        Path::new("missing-run"),
        &["--operator".into(), "closure-pair".into()],
    );
    assert_eq!(
        result.unwrap_err().to_string(),
        "closure-pair requires --incumbent ORIGINAL.csv"
    );
}
