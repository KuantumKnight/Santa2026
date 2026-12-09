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
