//! Bounded short-fork synthesis, independent of target-by-target radix choices.
//!
//! Each helper uses two values from the original construction. The final step
//! can combine two helpers, one helper and a known value, or two known values.
//! Shared helpers cost one node. This is not a complete three-step search:
//! source anchors and helpers are capped, one recipe is kept per helper value,
//! and dependent chains of two new helpers are outside the enumerated family.

use crate::graph::{Op, Recipes};
use santa2026::Puzzle;
use std::collections::{BTreeMap, BTreeSet, VecDeque};

const MAX_ANCHORS: usize = 64;
const MAX_FRONTIER: usize = 2048;
const MAX_CANDIDATES: usize = 4;

fn canonical(Op(symbol, a, b): Op) -> Op {
    if matches!(symbol, '+' | '*') && a > b {
        Op(symbol, b, a)
    } else {
        Op(symbol, a, b)
    }
}

// Interleave useful local values with a spread across the entire magnitude
// range. Taking the first N entries of a BTreeMap would favor only small values.
fn diverse_subset(values: &[u64], target: u64, budget: usize) -> BTreeSet<u64> {
    if values.len() <= budget {
        return values.iter().copied().collect();
    }
    let mut nearby = values.to_vec();
    nearby.sort_unstable_by_key(|&value| (target.abs_diff(value), value));
    let factors: Vec<_> = nearby
        .iter()
        .copied()
        .filter(|&value| target.is_multiple_of(value) || value.is_multiple_of(target))
        .collect();
    let mut spread = Vec::with_capacity(values.len());
    let mut intervals = VecDeque::from([(0, values.len())]);
    while let Some((start, end)) = intervals.pop_front() {
        if start < end {
            let middle = start + (end - start) / 2;
            spread.push(values[middle]);
            intervals.push_back((start, middle));
            intervals.push_back((middle + 1, end));
        }
    }
    let orders = [nearby, factors, values.to_vec(), spread];
    let mut cursors = [0; 4];
    let mut selected = BTreeSet::new();
    while selected.len() < budget {
        let mut progressed = false;
        for (order, cursor) in orders.iter().zip(&mut cursors) {
            while *cursor < order.len() && selected.contains(&order[*cursor]) {
                *cursor += 1;
            }
            if let Some(&value) = order.get(*cursor) {
                selected.insert(value);
                *cursor += 1;
                progressed = true;
            }
            if selected.len() == budget {
                break;
            }
        }
        if !progressed {
            break;
        }
    }
    selected
}

fn anchors(puzzle: &Puzzle, graph: &Recipes, target: u64) -> BTreeSet<u64> {
    let mut selected: BTreeSet<_> = puzzle.starting_values.iter().copied().collect();
    let available: Vec<_> = graph
        .keys()
        .copied()
        .filter(|&value| {
            value > 0
                && value <= puzzle.value_limit
                && value != target
                && !selected.contains(&value)
        })
        .collect();
    selected.extend(diverse_subset(
        &available,
        target,
        MAX_ANCHORS.saturating_sub(selected.len()),
    ));
    selected
}

fn retain(best: &mut Vec<Recipes>, addition: Recipes) {
    match best
        .binary_search_by(|existing| (existing.len(), existing).cmp(&(addition.len(), &addition)))
    {
        Ok(_) => (),
        Err(index) if index < MAX_CANDIDATES => {
            best.insert(index, addition);
            best.truncate(MAX_CANDIDATES);
        }
        Err(_) => (),
    }
}

fn inverse(target: u64, anchor: u64, limit: u64) -> [Option<Op>; 6] {
    [
        target
            .checked_sub(anchor)
            .filter(|&v| v > 0)
            .map(|other| Op('+', anchor, other)),
        anchor
            .checked_sub(target)
            .filter(|&v| v > 0)
            .map(|other| Op('-', anchor, other)),
        target
            .checked_add(anchor)
            .filter(|&v| v <= limit)
            .map(|other| Op('-', other, anchor)),
        target
            .is_multiple_of(anchor)
            .then(|| Op('*', anchor, target / anchor)),
        anchor
            .is_multiple_of(target)
            .then(|| Op('/', anchor, anchor / target)),
        target
            .checked_mul(anchor)
            .filter(|&v| v <= limit)
            .map(|other| Op('/', other, anchor)),
    ]
}

/// Extend the whole original graph with up to three new recipe nodes.
///
/// The caller supplies a structurally consistent graph, possibly missing puzzle
/// targets. Original recipes remain untouched. Helpers use only original values
/// and never replace an existing value or the target, so adding them cannot
/// introduce a dependency cycle. The caller still prunes, allocates registers,
/// and exactly replays each result before accepting a program.
pub fn candidates(puzzle: &Puzzle, graph: &Recipes, target: u64) -> Vec<Recipes> {
    if puzzle.check().is_err()
        || target == 0
        || target > puzzle.value_limit
        || graph.contains_key(&target)
        || puzzle.starting_values.contains(&target)
    {
        return Vec::new();
    }
    let known: BTreeSet<_> = puzzle
        .starting_values
        .iter()
        .copied()
        .chain(graph.keys().copied())
        .collect();
    let sources: Vec<_> = anchors(puzzle, graph, target).into_iter().collect();
    let mut one_step = Recipes::new();
    let mut best = Vec::new();
    // At most 64 * 65 / 2 unordered operand pairs, with six orientations each.
    // The temporary map is thus bounded before the smaller query-frontier cap.
    for (index, &a) in sources.iter().enumerate() {
        for &b in &sources[index..] {
            for op in [
                Op('+', a, b),
                Op('*', a, b),
                Op('-', a, b),
                Op('-', b, a),
                Op('/', a, b),
                Op('/', b, a),
            ] {
                let Some(value) = op.value(puzzle.value_limit) else {
                    continue;
                };
                let op = canonical(op);
                if value == target {
                    // A direct hit must not be lost when the frontier is capped.
                    retain(&mut best, BTreeMap::from([(target, op)]));
                } else if !known.contains(&value) {
                    one_step
                        .entry(value)
                        .and_modify(|existing| *existing = (*existing).min(op))
                        .or_insert(op);
                }
            }
        }
    }
    let helper_values: Vec<_> = one_step.keys().copied().collect();
    let retained = diverse_subset(&helper_values, target, MAX_FRONTIER);
    one_step.retain(|value, _| retained.contains(value));

    // Inverse queries avoid the quadratic cross product of the helper library.
    // One operand is from the bounded source/helper set; its partner may also be
    // any existing graph value, since retaining it needs no additional recipe.
    for anchor in sources.into_iter().chain(one_step.keys().copied()) {
        for op in inverse(target, anchor, puzzle.value_limit)
            .into_iter()
            .flatten()
        {
            let op @ Op(_, a, b) = canonical(op);
            if a == target
                || b == target
                || op.value(puzzle.value_limit) != Some(target)
                || ![a, b]
                    .into_iter()
                    .all(|value| known.contains(&value) || one_step.contains_key(&value))
            {
                continue;
            }
            let mut addition = Recipes::new();
            for value in [a, b] {
                if !known.contains(&value) {
                    addition.insert(value, one_step[&value]);
                }
            }
            addition.insert(target, op);
            retain(&mut best, addition);
        }
    }
    best.into_iter()
        .map(|addition| {
            let mut candidate = graph.clone();
            candidate.extend(addition);
            candidate
        })
        .collect()
}

#[cfg(test)]
mod tests {
    use super::*;
    use crate::graph::{emit, prune};
    use santa2026::evaluate;

    fn puzzle(starts: &[u64], targets: &[u64], limit: u64) -> Puzzle {
        Puzzle {
            id: "fork-recipe-test".into(),
            starting_values: starts.to_vec(),
            targets: targets.to_vec(),
            value_limit: limit,
            registers: 48,
        }
    }

    fn assert_valid(puzzle: &Puzzle, graph: &Recipes) -> usize {
        for (&value, &op) in graph {
            assert_eq!(op.value(puzzle.value_limit), Some(value));
        }
        let live = prune(puzzle, graph).expect("acyclic graph covers every target");
        let program = emit(puzzle, &live).expect("small fixture can be allocated");
        evaluate(puzzle, &program).expect("emitted program replays exactly")
    }

    #[test]
    fn synthesizes_certified_three_step_fork_examples() {
        for (starts, target) in [([9, 24, 47], 657), ([23, 61, 66], 3942)] {
            let puzzle = puzzle(&starts, &[target], 1_000_000);
            let results = candidates(&puzzle, &Recipes::new(), target);
            assert!(!results.is_empty());
            assert_eq!(results[0].len(), 3);
            for graph in results {
                assert_eq!(assert_valid(&puzzle, &graph), 3);
            }
        }
    }

    #[test]
    fn shared_helper_is_counted_once_for_square_and_double() {
        for (target, expected) in [(36, Op('*', 6, 6)), (12, Op('+', 6, 6))] {
            let puzzle = puzzle(&[3], &[target], 100);
            let results = candidates(&puzzle, &Recipes::new(), target);
            let graph = results
                .iter()
                .find(|graph| graph.get(&target) == Some(&expected))
                .expect("same helper can supply both operands");
            assert_eq!(graph.len(), 2);
            assert_eq!(graph[&6], Op('+', 3, 3));
            assert_eq!(assert_valid(&puzzle, graph), 2);
        }
    }

    #[test]
    fn division_is_exact_and_all_intermediates_respect_the_limit() {
        let exact = puzzle(&[21, 3], &[7], 100);
        let results = candidates(&exact, &Recipes::new(), 7);
        assert_eq!(results[0], BTreeMap::from([(7, Op('/', 21, 3))]));
        assert_eq!(assert_valid(&exact, &results[0]), 1);

        let inexact = puzzle(&[7, 2], &[3], 100);
        let results = candidates(&inexact, &Recipes::new(), 3);
        assert!(!results.is_empty());
        assert!(results.iter().all(|graph| graph.len() >= 2));
        for graph in results {
            assert_valid(&inexact, &graph);
        }

        let limited = puzzle(&[23, 61, 66], &[3942], 3942);
        for graph in candidates(&limited, &Recipes::new(), 3942) {
            assert!(!graph.contains_key(&4026));
            assert_valid(&limited, &graph);
        }
        let large = puzzle(
            &[santa2026::MAX_VALUE, santa2026::MAX_VALUE - 1],
            &[2],
            santa2026::MAX_VALUE,
        );
        for graph in candidates(&large, &Recipes::new(), 2) {
            assert_valid(&large, &graph);
        }
        assert!(
            inverse(
                santa2026::MAX_VALUE - 2,
                santa2026::MAX_VALUE,
                santa2026::MAX_VALUE
            )
            .into_iter()
            .flatten()
            .all(|op| op.value(santa2026::MAX_VALUE) == Some(santa2026::MAX_VALUE - 2))
        );
    }

    #[test]
    fn preserves_existing_recipes_and_their_dependencies() {
        let puzzle = puzzle(&[3], &[6, 18, 36], 100);
        let original = BTreeMap::from([(6, Op('+', 3, 3)), (18, Op('*', 3, 6))]);
        let results = candidates(&puzzle, &original, 36);
        assert!(!results.is_empty());
        for graph in results {
            for (value, op) in &original {
                assert_eq!(graph.get(value), Some(op));
            }
            assert_valid(&puzzle, &graph);
        }
        assert!(candidates(&puzzle, &original, 6).is_empty());
        assert!(candidates(&puzzle, &original, 3).is_empty());
    }

    #[test]
    fn caps_are_deterministic_with_all_48_starting_registers() {
        let starts: Vec<_> = (1..=48).collect();
        let puzzle = puzzle(&starts, &[657], 1_000_000);
        let original: Recipes = (1..=48)
            .map(|value| (value + 48, Op('+', value, 48)))
            .collect();
        let selected = anchors(&puzzle, &original, 657);
        assert_eq!(selected.len(), MAX_ANCHORS);
        assert!(starts.iter().all(|value| selected.contains(value)));
        let first = candidates(&puzzle, &original, 657);
        let second = candidates(&puzzle, &original, 657);
        assert!(!first.is_empty());
        assert_eq!(first, second);
        assert!(first.len() <= MAX_CANDIDATES);
        for graph in first {
            assert!(graph.len() <= original.len() + 3);
            for (value, op) in &original {
                assert_eq!(graph.get(value), Some(op));
            }
            assert_valid(&puzzle, &graph);
        }
        let values: Vec<_> = (1..=10_000).collect();
        let sampled = diverse_subset(&values, 9_999, MAX_FRONTIER);
        assert_eq!(sampled.len(), MAX_FRONTIER);
        assert!(sampled.contains(&9_999));
        assert!(sampled.contains(&5_001));
    }
}
