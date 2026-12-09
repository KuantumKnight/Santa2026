use crate::graph::{Op, Recipes, emit, emit_grouped, prune};
use crate::search::incumbent_graph;
use santa2026::{Program, Puzzle};
use std::collections::{HashMap, HashSet};

fn inverse(goal: u64, anchor: u64, limit: u64) -> [Option<(u64, Op)>; 6] {
    [
        goal.checked_sub(anchor)
            .filter(|&n| n != 0)
            .map(|n| (n, Op('+', anchor, n))),
        anchor
            .checked_sub(goal)
            .filter(|&n| n != 0)
            .map(|n| (n, Op('-', anchor, n))),
        goal.checked_add(anchor)
            .filter(|&n| n <= limit)
            .map(|n| (n, Op('-', n, anchor))),
        goal.is_multiple_of(anchor)
            .then_some((goal / anchor, Op('*', anchor, goal / anchor))),
        anchor
            .is_multiple_of(goal)
            .then_some((anchor / goal, Op('/', anchor, anchor / goal))),
        goal.checked_mul(anchor)
            .filter(|&n| n <= limit)
            .map(|n| (n, Op('/', n, anchor))),
    ]
}

fn canonical(op: Op) -> Op {
    let Op(symbol, a, b) = op;
    if matches!(symbol, '+' | '*') && a > b {
        Op(symbol, b, a)
    } else {
        op
    }
}

fn emit_shorter(puzzle: &Puzzle, graph: &Recipes, bound: usize) -> Option<Program> {
    if graph.len() >= bound {
        return None;
    }
    emit(puzzle, graph)
        .or_else(|| emit_grouped(puzzle, graph))
        .filter(|program| program.len() < bound)
}

fn detached_count(
    graph: &Recipes,
    uses: &HashMap<u64, usize>,
    old: Op,
    removed_uses: &mut HashMap<u64, usize>,
    pending: &mut Vec<u64>,
) -> usize {
    let Op(_, a, b) = old;
    removed_uses.clear();
    pending.extend([a, b]);
    let mut count = 0;
    while let Some(value) = pending.pop() {
        let Some(&Op(_, a, b)) = graph.get(&value) else {
            continue;
        };
        let removed = removed_uses.entry(value).or_default();
        *removed += 1;
        if *removed == uses[&value] {
            count += 1;
            pending.extend([a, b]);
        }
    }
    count
}

pub fn improve(puzzle: &Puzzle, program: &Program, rounds: usize) -> Option<Program> {
    let mut graph = incumbent_graph(puzzle, program)?;
    let mut best = emit_shorter(puzzle, &graph, program.len());
    for _ in 0..rounds {
        let mut uses = HashMap::<u64, usize>::new();
        for &target in &puzzle.targets {
            *uses.entry(target).or_default() += 1;
        }
        for &Op(_, a, b) in graph.values() {
            *uses.entry(a).or_default() += 1;
            *uses.entry(b).or_default() += 1;
        }
        let mut values: Vec<_> = graph
            .keys()
            .copied()
            .chain(puzzle.starting_values.iter().copied())
            .collect();
        values.sort_unstable();
        values.dedup();
        let index: HashSet<_> = values.iter().copied().collect();
        let mut proposals = Vec::new();
        let mut tried = HashSet::new();
        let mut removed_uses = HashMap::new();
        let mut pending = Vec::new();
        for (&goal, &old) in &graph {
            let Op(_, old_a, old_b) = old;
            // A strict DAG reduction must first disconnect at least one old operand.
            let can_drop = |value| {
                graph.contains_key(&value) && uses[&value] == if old_a == old_b { 2 } else { 1 }
            };
            let drop_a = can_drop(old_a);
            let drop_b = can_drop(old_b);
            if !drop_a && !drop_b {
                continue;
            }
            // Adding new operands can rescue detached nodes but can never detach more.
            let upper_bound = detached_count(&graph, &uses, old, &mut removed_uses, &mut pending);
            tried.clear();
            for &anchor in &values {
                if anchor == goal {
                    continue;
                }
                for (other, op) in inverse(goal, anchor, puzzle.value_limit)
                    .into_iter()
                    .flatten()
                {
                    if other == goal || !index.contains(&other) {
                        continue;
                    }
                    let op @ Op(symbol, a, b) = canonical(op);
                    if !(drop_a && a != old_a && b != old_a || drop_b && a != old_b && b != old_b)
                        || !tried.insert((symbol, a, b))
                    {
                        continue;
                    }
                    proposals.push((std::cmp::Reverse(upper_bound), goal, op));
                }
            }
        }
        proposals.sort_unstable();
        let mut selected = None;
        let mut trial = graph.clone();
        for (std::cmp::Reverse(upper_bound), goal, op) in proposals {
            let bound = best.as_ref().map_or(program.len(), Vec::len);
            if graph.len() - upper_bound >= bound {
                break;
            }
            let old = trial
                .insert(goal, op)
                .expect("replacement has an existing recipe");
            let live = prune(puzzle, &trial);
            trial.insert(goal, old);
            if let Some(live) = live
                && let Some(candidate) = emit_shorter(puzzle, &live, bound)
            {
                best = Some(candidate);
                selected = Some(live);
            }
        }
        let Some(next) = selected else { break };
        graph = next;
    }
    best
}

// These are invocation-wide limits, not limits renewed for every shared node.
// The original strict pass remains available separately as `improve`.
const COORDINATED_ROUNDS: usize = 16;
const SHARED_NODES: usize = 64;
const ANCHOR_SCANS: usize = 16_384;
const ALTERNATIVES: usize = 8;
const PAIR_TRIALS: usize = 256;

struct PairBudget {
    shared_nodes: usize,
    anchor_scans: usize,
    pairs: usize,
}

fn consumer_index(graph: &Recipes) -> HashMap<u64, Vec<u64>> {
    let mut consumers = HashMap::<u64, Vec<u64>>::new();
    for (&goal, &Op(_, a, b)) in graph {
        // Count distinct recipes: a repeated operand is still one consumer.
        for operand in [Some(a), (a != b).then_some(b)].into_iter().flatten() {
            if graph.contains_key(&operand) {
                consumers.entry(operand).or_default().push(goal);
            }
        }
    }
    consumers
}

fn descendants(shared: u64, consumers: &HashMap<u64, Vec<u64>>) -> HashSet<u64> {
    let mut forbidden = HashSet::from([shared]);
    let mut pending = vec![shared];
    while let Some(value) = pending.pop() {
        for &consumer in consumers.get(&value).into_iter().flatten() {
            if forbidden.insert(consumer) {
                pending.push(consumer);
            }
        }
    }
    forbidden
}

fn independent_alternatives(
    goal: u64,
    values: &[u64],
    index: &HashSet<u64>,
    forbidden: &HashSet<u64>,
    limit: u64,
    budget: &mut PairBudget,
) -> Vec<Op> {
    let mut alternatives = std::collections::BTreeSet::new();
    // `values` is sorted; the truncated proposal set is deterministic.
    for &anchor in values {
        if budget.anchor_scans == 0 {
            break;
        }
        budget.anchor_scans -= 1;
        if forbidden.contains(&anchor) || anchor == goal {
            continue;
        }
        for (other, op) in inverse(goal, anchor, limit).into_iter().flatten() {
            if other == goal || forbidden.contains(&other) || !index.contains(&other) {
                continue;
            }
            // Check forward arithmetic as well as inverse lookup membership.
            if op.value(limit) == Some(goal) {
                alternatives.insert(canonical(op));
                if alternatives.len() == ALTERNATIVES {
                    return alternatives.into_iter().collect();
                }
            }
        }
    }
    alternatives.into_iter().collect()
}

fn coordinated_round(
    puzzle: &Puzzle,
    graph: &Recipes,
    bound: usize,
    budget: &mut PairBudget,
) -> Option<(Recipes, Program)> {
    let consumers = consumer_index(graph);
    let targets: HashSet<_> = puzzle.targets.iter().copied().collect();
    let mut values: Vec<_> = graph
        .keys()
        .copied()
        .chain(puzzle.starting_values.iter().copied())
        .collect();
    values.sort_unstable();
    values.dedup();
    let index: HashSet<_> = values.iter().copied().collect();
    let mut best: Option<(Recipes, Program)> = None;
    let mut trial = graph.clone();
    for &shared in graph.keys() {
        if budget.shared_nodes == 0 || budget.anchor_scans == 0 || budget.pairs == 0 {
            break;
        }
        if targets.contains(&shared) {
            continue;
        }
        let Some(uses) = consumers.get(&shared) else {
            continue;
        };
        let &[first, second] = uses.as_slice() else {
            continue;
        };
        budget.shared_nodes -= 1;
        // An existing descendant is not an independent replacement operand:
        // using one can keep `shared` alive or create a cycle through a consumer.
        let forbidden = descendants(shared, &consumers);
        let left = independent_alternatives(
            first,
            &values,
            &index,
            &forbidden,
            puzzle.value_limit,
            budget,
        );
        if left.is_empty() {
            continue;
        }
        let right = independent_alternatives(
            second,
            &values,
            &index,
            &forbidden,
            puzzle.value_limit,
            budget,
        );
        let old_first = graph[&first];
        let old_second = graph[&second];
        for first_op in left {
            for &second_op in &right {
                if budget.pairs == 0 {
                    return best;
                }
                budget.pairs -= 1;
                trial.insert(first, first_op);
                trial.insert(second, second_op);
                // Neither substitution has to improve the graph on its own.
                // Preserve all targets, then judge the actual allocated program.
                let live = prune(puzzle, &trial);
                trial.insert(first, old_first);
                trial.insert(second, old_second);
                let bound = best.as_ref().map_or(bound, |(_, program)| program.len());
                if let Some(live) = live
                    && let Some(program) = emit_shorter(puzzle, &live, bound)
                {
                    best = Some((live, program));
                }
            }
        }
    }
    best
}

/// Extend strict closure with bounded, coordinated existing-value rewrites.
///
/// Each pair replaces the two distinct consumers of a non-target shared node.
/// Operands may not depend on that shared node. This deliberately excludes
/// general neutral-move search, larger fan-outs, and new intermediate values.
/// The paired phase has invocation-wide caps of 64 shared nodes, 16,384 anchor
/// scans, and 256 pair trials, with at most eight alternatives per consumer.
/// The paired phase has at most min(rounds, 16) rounds. The initial strict pass
/// and, after a paired improvement, the final strict pass each use that limit.
/// Zero rounds only performs the reference pass's pruning/re-emission.
/// Every returned program is replayed by the emitter and strictly shorter.
pub fn improve_coordinated(puzzle: &Puzzle, program: &Program, rounds: usize) -> Option<Program> {
    let rounds = rounds.min(COORDINATED_ROUNDS);
    let mut current = improve(puzzle, program, rounds).unwrap_or_else(|| program.clone());
    let mut graph = incumbent_graph(puzzle, &current)?;
    let mut budget = PairBudget {
        shared_nodes: SHARED_NODES,
        anchor_scans: ANCHOR_SCANS,
        pairs: PAIR_TRIALS,
    };
    let mut paired_improvement = false;
    for _ in 0..rounds {
        if budget.shared_nodes == 0 || budget.anchor_scans == 0 || budget.pairs == 0 {
            break;
        }
        let Some((next_graph, next_program)) =
            coordinated_round(puzzle, &graph, current.len(), &mut budget)
        else {
            break;
        };
        graph = next_graph;
        current = next_program;
        paired_improvement = true;
    }
    if paired_improvement && let Some(cleaned) = improve(puzzle, &current, rounds) {
        current = cleaned;
    }
    (current.len() < program.len()).then_some(current)
}

#[cfg(test)]
mod coordinated_tests {
    use super::*;
    use santa2026::{Instruction, evaluate};

    fn puzzle(starting_values: Vec<u64>, targets: Vec<u64>, value_limit: u64) -> Puzzle {
        Puzzle {
            id: "coordinated".into(),
            starting_values,
            targets,
            value_limit,
            registers: santa2026::REGISTERS,
        }
    }

    fn shared_twelve() -> (Puzzle, Program) {
        (
            puzzle(vec![3, 4, 5, 7, 9], vec![15, 21], 100),
            vec![
                Instruction('*', 0, 1, 5),
                Instruction('+', 5, 0, 6),
                Instruction('+', 5, 4, 7),
            ],
        )
    }

    #[test]
    fn pairs_cross_a_neutral_rewrite_and_are_deterministic() {
        let (p, incumbent) = shared_twelve();
        assert_eq!(evaluate(&p, &incumbent).unwrap(), 3);
        assert!(improve(&p, &incumbent, 8).is_none());
        let shorter = improve_coordinated(&p, &incumbent, 8).unwrap();
        assert_eq!(evaluate(&p, &shorter).unwrap(), 2);
        assert_eq!(
            improve_coordinated(&p, &incumbent, usize::MAX).unwrap(),
            shorter
        );
    }

    #[test]
    fn shared_targets_keep_their_historical_coverage() {
        let (mut p, incumbent) = shared_twelve();
        p.targets.push(12);
        assert_eq!(evaluate(&p, &incumbent).unwrap(), 3);
        assert!(improve_coordinated(&p, &incumbent, 8).is_none());
    }

    #[test]
    fn repeated_operand_still_counts_as_one_of_two_consumers() {
        let p = puzzle(vec![3, 4, 9], vec![12, 18], 100);
        let incumbent = vec![
            Instruction('+', 0, 0, 3),
            Instruction('+', 3, 3, 4),
            Instruction('*', 3, 0, 5),
        ];
        assert!(improve(&p, &incumbent, 8).is_none());
        let shorter = improve_coordinated(&p, &incumbent, 8).unwrap();
        assert_eq!(evaluate(&p, &shorter).unwrap(), 2);
    }

    #[test]
    fn paired_rewrites_can_use_exact_division() {
        let p = puzzle(vec![4, 7, 12, 14, 24], vec![6, 21], 100);
        let incumbent = vec![
            Instruction('*', 1, 2, 5),
            Instruction('/', 5, 3, 6),
            Instruction('/', 5, 0, 7),
        ];
        assert!(improve(&p, &incumbent, 8).is_none());
        let shorter = improve_coordinated(&p, &incumbent, 8).unwrap();
        assert_eq!(evaluate(&p, &shorter).unwrap(), 2);
        assert!(shorter.iter().any(|instruction| instruction.0 == '/'));
    }

    #[test]
    fn descendants_are_not_free_operands_for_cyclic_replacements() {
        let p = puzzle(vec![3], vec![12, 18], 30);
        let incumbent = vec![
            Instruction('+', 0, 0, 1),
            Instruction('+', 1, 1, 2),
            Instruction('+', 2, 1, 3),
        ];
        assert_eq!(evaluate(&p, &incumbent).unwrap(), 3);
        // 12 = 18 - 6 would introduce a cycle; 18 = 3 * 6 still needs 6.
        assert!(improve_coordinated(&p, &incumbent, 8).is_none());
    }

    #[test]
    fn invalid_arithmetic_is_rejected_even_after_target_coverage() {
        let (mut p, incumbent) = shared_twelve();
        p.value_limit = 21;
        for trailing in [Instruction('*', 4, 4, 5), Instruction('/', 4, 1, 5)] {
            let mut invalid = incumbent.clone();
            invalid.push(trailing);
            assert!(improve_coordinated(&p, &invalid, 8).is_none());
        }
    }

    #[test]
    fn zero_rounds_only_prunes_and_reemits() {
        let (p, incumbent) = shared_twelve();
        assert!(improve_coordinated(&p, &incumbent, 0).is_none());
        let p = puzzle(vec![3], vec![6], 10);
        let redundant = vec![Instruction('/', 0, 0, 1), Instruction('+', 0, 0, 2)];
        let shorter = improve_coordinated(&p, &redundant, 0).unwrap();
        assert_eq!(evaluate(&p, &shorter).unwrap(), 1);
    }
}
