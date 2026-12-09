use crate::graph::{Op, Recipes, emit, emit_recomputed, prune};
use santa2026::{Instruction, Program, Puzzle, evaluate};
use std::collections::{BTreeMap, BTreeSet};

const BASES: [u64; 22] = [
    2, 3, 4, 5, 7, 8, 10, 11, 16, 21, 32, 64, 97, 128, 191, 256, 383, 512, 769, 1024, 1536, 2048,
];

fn insert(graph: &mut Recipes, puzzle: &Puzzle, op: Op) -> Option<u64> {
    let value = op.value(puzzle.value_limit)?;
    if !puzzle.starting_values.contains(&value) {
        graph.entry(value).or_insert(op);
    }
    Some(value)
}

fn radix(graph: &mut Recipes, puzzle: &Puzzle, target: u64, base: u64, signed: bool) -> Option<()> {
    if graph.contains_key(&target) || puzzle.starting_values.contains(&target) {
        return Some(());
    }
    let seed = puzzle.starting_values[0];
    if target == 1 {
        insert(graph, puzzle, Op('/', seed, seed))?;
    } else if target < base || base > puzzle.value_limit {
        let half = target / 2;
        radix(graph, puzzle, half, base, false)?;
        let even = insert(graph, puzzle, Op('+', half, half))?;
        if !target.is_multiple_of(2) {
            radix(graph, puzzle, 1, base, false)?;
            insert(graph, puzzle, Op('+', even, 1))?;
        }
    } else {
        let remainder = target % base;
        let round_up = signed && remainder > base / 2 && target / base < puzzle.value_limit / base;
        let quotient = target / base + u64::from(round_up);
        if target == base {
            return radix(graph, puzzle, target, base + 1, false);
        }
        radix(graph, puzzle, quotient, base, signed)?;
        radix(graph, puzzle, base, base + 1, false)?;
        let product = insert(graph, puzzle, Op('*', quotient, base))?;
        if remainder != 0 {
            let offset = if round_up {
                base - remainder
            } else {
                remainder
            };
            radix(graph, puzzle, offset, base, false)?;
            insert(
                graph,
                puzzle,
                Op(if round_up { '-' } else { '+' }, product, offset),
            )?;
        }
    }
    Some(())
}

#[derive(Clone, Copy)]
struct SearchBias<'a> {
    offset: usize,
    one_step: &'a Recipes,
    shared_factors: &'a [u64],
    cheap: &'a Recipes,
    joint: bool,
    short_recipes: bool,
}

fn starter_recipes(puzzle: &Puzzle) -> Recipes {
    let mut recipes = Recipes::new();
    for &a in &puzzle.starting_values {
        for &b in &puzzle.starting_values {
            for operator in ['+', '-', '*', '/'] {
                let op = Op(operator, a, b);
                if let Some(value) = op.value(puzzle.value_limit)
                    && !puzzle.starting_values.contains(&value)
                {
                    recipes.entry(value).or_insert(op);
                }
            }
        }
    }
    recipes
}

fn cheap_frontier(puzzle: &Puzzle, one_step: &Recipes) -> Recipes {
    let mut cheap = Recipes::new();
    for &a in one_step.keys().take(32) {
        for &b in &puzzle.starting_values {
            for op in [
                Op('+', a, b),
                Op('-', a, b),
                Op('-', b, a),
                Op('*', a, b),
                Op('/', a, b),
                Op('/', b, a),
            ] {
                if let Some(value) = op.value(puzzle.value_limit)
                    && !one_step.contains_key(&value)
                    && !puzzle.starting_values.contains(&value)
                {
                    cheap.entry(value).or_insert(op);
                }
            }
        }
    }
    cheap
}

fn materialize(
    graph: &mut Recipes,
    puzzle: &Puzzle,
    value: u64,
    bias: SearchBias<'_>,
) -> Option<()> {
    if graph.contains_key(&value) || puzzle.starting_values.contains(&value) {
        return Some(());
    }
    let &op @ Op(_, a, b) = bias
        .one_step
        .get(&value)
        .or_else(|| bias.cheap.get(&value))?;
    materialize(graph, puzzle, a, bias)?;
    materialize(graph, puzzle, b, bias)?;
    insert(graph, puzzle, op)?;
    Some(())
}

fn indexed_candidates(
    puzzle: &Puzzle,
    graph: &Recipes,
    target: u64,
    bias: SearchBias<'_>,
) -> Vec<Recipes> {
    let mut candidates = Vec::new();
    let mut best = graph.len() + 5;
    for a in graph
        .keys()
        .copied()
        .chain(puzzle.starting_values.iter().copied())
        .chain(bias.cheap.keys().copied().take(128))
    {
        for op in [
            target
                .checked_sub(a)
                .filter(|&v| v > 0)
                .map(|v| Op('+', a, v)),
            a.checked_sub(target)
                .filter(|&v| v > 0)
                .map(|v| Op('-', a, v)),
            target.is_multiple_of(a).then_some(Op('*', a, target / a)),
        ]
        .into_iter()
        .flatten()
        {
            let Op(_, _, b) = op;
            if b == target
                || a == target
                || !(graph.contains_key(&b)
                    || puzzle.starting_values.contains(&b)
                    || bias.one_step.contains_key(&b)
                    || bias.cheap.contains_key(&b))
            {
                continue;
            }
            let mut candidate = graph.clone();
            if materialize(&mut candidate, puzzle, a, bias).is_some()
                && materialize(&mut candidate, puzzle, b, bias).is_some()
                && insert(&mut candidate, puzzle, op) == Some(target)
                && candidate.len() <= best
            {
                best = candidate.len();
                candidates.push(candidate);
                if candidates.len() == 4 {
                    return candidates;
                }
            }
        }
    }
    candidates
}

pub(crate) fn incumbent_graph(puzzle: &Puzzle, program: &Program) -> Option<Recipes> {
    evaluate(puzzle, program).ok()?;
    let mut registers = [0; santa2026::REGISTERS];
    registers[..puzzle.starting_values.len()].copy_from_slice(&puzzle.starting_values);
    let mut graph = Recipes::new();
    for &Instruction(symbol, a, b, output) in program {
        let op = Op(symbol, registers[a], registers[b]);
        let value = op.value(puzzle.value_limit)?;
        registers[output] = value;
        graph.entry(value).or_insert(op);
    }
    prune(puzzle, &graph)
}

fn shared_factors(targets: &[u64]) -> Vec<u64> {
    let mut counts = BTreeMap::<u64, usize>::new();
    for (index, &first) in targets.iter().enumerate() {
        for &second in &targets[index + 1..] {
            let (mut a, mut b) = (first, second);
            while b != 0 {
                (a, b) = (b, a % b);
            }
            if a >= 16 && a < first.min(second) {
                *counts.entry(a).or_default() += 1;
            }
        }
    }
    let mut factors: Vec<_> = counts.into_iter().collect();
    factors.sort_unstable_by_key(|&(factor, count)| (std::cmp::Reverse(count), factor));
    factors
        .into_iter()
        .take(8)
        .map(|(factor, _)| factor)
        .collect()
}

// Choose each split independently. The lowest-cost split often reuses a divisor,
// a quotient, or the signed remainder produced earlier for another target.
fn adaptive_radix(
    graph: &mut Recipes,
    puzzle: &Puzzle,
    target: u64,
    bias: SearchBias<'_>,
) -> Option<()> {
    let known = |value| graph.contains_key(&value) || puzzle.starting_values.contains(&value);
    if known(target) {
        return Some(());
    }
    if let Some(&op) = bias.one_step.get(&target) {
        insert(graph, puzzle, op)?;
        return Some(());
    }
    if target == 1 {
        return radix(graph, puzzle, 1, 2, false);
    }
    if target <= 8192 {
        let direct = puzzle
            .starting_values
            .iter()
            .copied()
            .chain(graph.range(1..=16384).map(|(&value, _)| value))
            .find_map(|a| {
                [
                    target
                        .checked_sub(a)
                        .filter(|&b| b != 0)
                        .map(|b| Op('+', a, b)),
                    a.checked_sub(target)
                        .filter(|&b| b != 0)
                        .map(|b| Op('-', a, b)),
                    target.is_multiple_of(a).then_some(Op('*', a, target / a)),
                    a.is_multiple_of(target).then_some(Op('/', a, a / target)),
                ]
                .into_iter()
                .flatten()
                .find(|&Op(_, _, b)| known(b))
            });
        if let Some(op) = direct {
            insert(graph, puzzle, op)?;
            return Some(());
        }
    }
    let estimate = |value: u64| -> u32 {
        if value == 0 || known(value) {
            0
        } else if bias.one_step.contains_key(&value) {
            3
        } else {
            3 + 2 * value.ilog2() + value.count_ones()
        }
    };

    let mut best = None;
    let mut rank = u32::MAX;
    for base in BASES
        .iter()
        .copied()
        .cycle()
        .skip(bias.offset)
        .take(BASES.len())
        .chain(puzzle.starting_values.iter().copied())
        .chain(bias.one_step.keys().copied())
        .chain(bias.shared_factors.iter().copied())
        .chain(graph.range(2..=8192).map(|(&value, _)| value))
    {
        if base < 2 || base >= target {
            continue;
        }
        let quotient = target / base;
        let remainder = target % base;
        for upward in [false, true] {
            if upward && (remainder == 0 || quotient >= puzzle.value_limit / base) {
                continue;
            }
            let q = quotient + u64::from(upward);
            let r = if upward { base - remainder } else { remainder };
            let product = q * base;
            let cost = if known(product) {
                0
            } else {
                3 + estimate(base) + if q == base { 0 } else { estimate(q) }
            } + if r == 0 { 0 } else { 3 + estimate(r) };
            if cost < rank {
                rank = cost;
                best = Some((base, q, r, upward));
            }
        }
    }
    let Some((base, quotient, remainder, upward)) = best else {
        return radix(graph, puzzle, target, 2, false);
    };
    if !known(quotient * base) {
        adaptive_radix(graph, puzzle, base, bias)?;
        adaptive_radix(graph, puzzle, quotient, bias)?;
        insert(graph, puzzle, Op('*', quotient, base))?;
    }
    if remainder != 0 {
        adaptive_radix(graph, puzzle, remainder, bias)?;
        insert(
            graph,
            puzzle,
            Op(if upward { '-' } else { '+' }, quotient * base, remainder),
        )?;
    }
    Some(())
}

// A small, bounded backward beam. Every edge uses one already available operand.
fn backward(puzzle: &Puzzle, graph: &Recipes, target: u64) -> Vec<Recipes> {
    let known: BTreeSet<_> = graph
        .keys()
        .copied()
        .chain(puzzle.starting_values.iter().copied())
        .collect();
    if known.contains(&target) {
        return vec![graph.clone()];
    }
    const DEPTH: usize = 3;
    let mut frontier = vec![(target, [None::<(u64, Op)>; DEPTH])];
    let mut solutions = Vec::new();
    let rank = |value: u64| (value.ilog2(), value.count_ones(), value);
    const WIDTH: usize = 10;
    for depth in 0..DEPTH {
        let mut next: Vec<(u64, [_; DEPTH])> = Vec::with_capacity(WIDTH + 1);
        for (value, path) in frontier {
            for anchor in known.iter().copied() {
                let limit = puzzle.value_limit;
                let subtract = value.checked_add(anchor).filter(|&n| n <= limit);
                let multiply = (anchor > 1 && value % anchor == 0).then_some(value / anchor);
                let divide = (anchor > 1 && value <= limit / anchor).then(|| value * anchor);
                let candidates = [
                    value.checked_sub(anchor).map(|n| (n, Op('+', anchor, n))),
                    subtract.map(|n| (n, Op('-', n, anchor))),
                    multiply.map(|n| (n, Op('*', anchor, n))),
                    divide.map(|n| (n, Op('/', n, anchor))),
                    anchor.checked_sub(value).map(|n| (n, Op('-', anchor, n))),
                    (value > 1 && anchor % value == 0)
                        .then_some((anchor / value, Op('/', anchor, anchor / value))),
                ];
                for (needed, op) in candidates.into_iter().flatten() {
                    if needed == 0
                        || needed == value
                        || path.iter().flatten().any(|&(v, _)| v == needed)
                    {
                        continue;
                    }
                    let mut path = path;
                    path[depth] = Some((value, op));
                    if known.contains(&needed) {
                        let mut result = graph.clone();
                        result.extend(path.into_iter().flatten());
                        solutions.push(result);
                        if solutions.len() == 6 {
                            return solutions;
                        }
                    } else if depth + 1 < DEPTH {
                        let key = rank(needed);
                        if next.len() == WIDTH && key > rank(next[WIDTH - 1].0) {
                            continue;
                        }
                        match next.binary_search_by_key(&key, |&(value, _)| rank(value)) {
                            Ok(index) => {
                                if path < next[index].1 {
                                    next[index].1 = path;
                                }
                            }
                            Err(index) => {
                                next.insert(index, (needed, path));
                                if next.len() > WIDTH {
                                    next.pop();
                                }
                            }
                        }
                    }
                }
            }
        }
        frontier = next;
    }
    solutions
}

fn options(puzzle: &Puzzle, graph: &Recipes, target: u64, bias: SearchBias<'_>) -> Vec<Recipes> {
    let mut candidates = backward(puzzle, graph, target);
    if bias.short_recipes {
        candidates.extend(crate::recipes::candidates(puzzle, graph, target));
    }
    if bias.joint && !graph.contains_key(&target) && !puzzle.starting_values.contains(&target) {
        candidates.extend(indexed_candidates(puzzle, graph, target, bias));
    }
    for step in [0, 1, 3, 6] {
        let mut candidate = graph.clone();
        let base = BASES[(bias.offset + step) % BASES.len()];
        if radix(&mut candidate, puzzle, target, base, step % 2 == 1).is_some() {
            candidates.push(candidate);
        }
    }
    if target > 2 {
        let mut adaptive = graph.clone();
        if adaptive_radix(&mut adaptive, puzzle, target, bias).is_some() {
            candidates.push(adaptive);
        }
    }
    let nearest = graph
        .range(..target)
        .next_back()
        .into_iter()
        .chain(graph.range(target..).next())
        .map(|(&value, _)| value);
    for anchor in nearest {
        let gap = target.abs_diff(anchor);
        if gap == 0 || gap > target / 256 {
            continue;
        }
        let mut candidate = graph.clone();
        if adaptive_radix(&mut candidate, puzzle, gap, bias).is_some() {
            let op = if anchor < target { '+' } else { '-' };
            if insert(&mut candidate, puzzle, Op(op, anchor, gap)).is_some() {
                candidates.push(candidate);
            }
        }
    }
    candidates.sort_unstable_by(|a, b| (a.len(), a).cmp(&(b.len(), b)));
    candidates.dedup();
    candidates.truncate(4);
    candidates
}

struct Random(u64);

impl Random {
    fn next(&mut self, range: usize) -> usize {
        self.0 = self.0.wrapping_add(0x9e3779b97f4a7c15);
        let mut x = self.0;
        x = (x ^ (x >> 30)).wrapping_mul(0xbf58476d1ce4e5b9);
        x = (x ^ (x >> 27)).wrapping_mul(0x94d049bb133111eb);
        ((x ^ (x >> 31)) % range as u64) as usize
    }
}

fn rebuild(
    puzzle: &Puzzle,
    graph: &Recipes,
    roots: Vec<u64>,
    bias: SearchBias<'_>,
) -> Vec<Recipes> {
    let missing: Vec<_> = roots
        .iter()
        .copied()
        .filter(|target| !graph.contains_key(target) && !puzzle.starting_values.contains(target))
        .collect();
    let mut beam = vec![graph.clone()];
    let mut pending = roots;
    while !pending.is_empty() {
        // Prefer a target that a current candidate already covers.
        let index = pending
            .iter()
            .position(|target| {
                puzzle.starting_values.contains(target)
                    || beam.iter().any(|g| g.contains_key(target))
            })
            .unwrap_or(0);
        let target = pending.remove(index);
        let mut next: Vec<_> = beam
            .iter()
            .flat_map(|graph| options(puzzle, graph, target, bias))
            .collect();
        next.sort_unstable_by(|a, b| {
            let bound = |g: &Recipes| {
                g.len()
                    + pending
                        .iter()
                        .filter(|&v| !g.contains_key(v) && !puzzle.starting_values.contains(v))
                        .count()
            };
            (bound(a), a.len(), a).cmp(&(bound(b), b.len(), b))
        });
        next.dedup();
        next.truncate(3);
        beam = next;
    }
    if (2..=4).contains(&missing.len())
        && let Some(best) = beam.first()
    {
        let mut best = best.clone();
        // shortcut: exact only over retained recipes and the work cap, expand after a measurable gain.
        let mut budget = 128;
        search_small_cut(puzzle, graph, &missing, bias, &mut best, &mut budget);
        if best.len() < beam[0].len() {
            beam.insert(0, best);
            beam.truncate(3);
        }
    }
    beam
}

fn companion(targets: &[u64]) -> Option<u64> {
    targets
        .iter()
        .copied()
        .skip(1)
        .map(|value| {
            let score = targets
                .iter()
                .copied()
                .filter(|&peer| {
                    if value == peer {
                        return false;
                    }
                    let (hi, lo) = (value.max(peer), value.min(peer));
                    hi - lo <= hi / 128 || (hi.is_multiple_of(lo) && hi / lo <= 64)
                })
                .count();
            (score, std::cmp::Reverse(value))
        })
        .max()
        .map(|(_, value)| value.0)
}

fn joint_rebuild(
    puzzle: &Puzzle,
    graph: &Recipes,
    roots: &[u64],
    bias: SearchBias<'_>,
    guided: bool,
) -> Vec<Recipes> {
    let mut beam = vec![graph.clone()];
    let mut missing = Vec::new();
    while !beam.is_empty() {
        let mut next = Vec::new();
        let mut finished = true;
        for state in &beam {
            missing.clear();
            missing.extend(roots.iter().copied().filter(|target| {
                !state.contains_key(target) && !puzzle.starting_values.contains(target)
            }));
            if missing.is_empty() {
                next.push(state.clone());
                continue;
            }
            finished = false;
            let alternative = if guided {
                companion(&missing)
            } else {
                missing.get(1).copied()
            };
            for target in [Some(missing[0]), alternative].into_iter().flatten() {
                next.extend(options(puzzle, state, target, bias));
            }
        }
        if finished {
            return next;
        }
        next.sort_unstable_by(|a, b| {
            let rank = |g: &Recipes| {
                g.len()
                    + roots
                        .iter()
                        .filter(|&target| {
                            !g.contains_key(target) && !puzzle.starting_values.contains(target)
                        })
                        .count()
            };
            (rank(a), a).cmp(&(rank(b), b))
        });
        next.dedup();
        next.truncate(4);
        beam = next;
    }
    beam
}

fn search_small_cut(
    puzzle: &Puzzle,
    graph: &Recipes,
    pending: &[u64],
    bias: SearchBias<'_>,
    best: &mut Recipes,
    budget: &mut usize,
) {
    if *budget == 0 {
        return;
    }
    *budget -= 1;
    let lower_bound = graph.len()
        + pending
            .iter()
            .filter(|target| !graph.contains_key(target))
            .count();
    if lower_bound >= best.len() {
        return;
    }
    let Some((&target, remaining)) = pending.split_first() else {
        *best = graph.clone();
        return;
    };
    for candidate in options(puzzle, graph, target, bias) {
        search_small_cut(puzzle, &candidate, remaining, bias, best, budget);
    }
}

fn cut(graph: &Recipes, start: u64) -> Recipes {
    let mut retained = graph.clone();
    let mut removed = BTreeSet::from([start]);
    while !removed.is_empty() {
        for value in &removed {
            retained.remove(value);
        }
        removed = retained
            .iter()
            .filter_map(|(&v, &Op(_, a, b))| {
                (removed.contains(&a) || removed.contains(&b)).then_some(v)
            })
            .collect();
    }
    retained
}

fn streaming(puzzle: &Puzzle) -> Option<Program> {
    let mut program = Program::new();
    let mut targets: BTreeSet<u64> = puzzle.targets.iter().copied().collect();
    for value in &puzzle.starting_values {
        targets.remove(value);
    }
    if targets.is_empty() {
        return Some(program);
    }
    program.push(Instruction('/', 0, 0, 0));
    targets.remove(&1);
    for target in targets {
        let high = target.ilog2();
        let mut register = 0;
        for bit in (0..high).rev() {
            program.push(Instruction('+', register, register, 1));
            register = 1;
            if target & (1 << bit) != 0 {
                program.push(Instruction('+', 1, 0, 1));
            }
        }
    }
    evaluate(puzzle, &program).ok()?;
    Some(program)
}

pub struct Outcome {
    pub program: Option<Program>,
    pub trials: Vec<Trial>,
}

#[derive(serde::Serialize)]
pub struct Trial {
    pub operator: &'static str,
    pub saved: usize,
    pub micros: u64,
    pub baseline: bool,
}

pub fn solve(
    puzzle: &Puzzle,
    seed: u64,
    work: usize,
    operator: &'static str,
    incumbent: Option<&Program>,
) -> Outcome {
    if matches!(operator, "closure" | "closure-pair") {
        let mut program = incumbent.cloned().or_else(|| streaming(puzzle));
        let mut trials = Vec::new();
        if let Some(current) = &program {
            let start = std::time::Instant::now();
            let candidate = if operator == "closure-pair" {
                crate::closure::improve_coordinated(puzzle, current, work)
            } else {
                crate::closure::improve(puzzle, current, work)
            };
            let saved = candidate.as_ref().map_or(0, |p| current.len() - p.len());
            program = candidate.or(program);
            trials.push(Trial {
                operator,
                saved,
                micros: start.elapsed().as_micros() as u64,
                baseline: false,
            });
        }
        return Outcome { program, trials };
    }
    let mut random = Random(seed);
    let one_step = starter_recipes(puzzle);
    let mut best = incumbent.cloned().or_else(|| streaming(puzzle));
    let mut pool = Vec::<(usize, Recipes)>::new();
    if let Some(program) = incumbent
        && let Some(graph) = incumbent_graph(puzzle, program)
    {
        pool.push((program.len(), graph));
    }
    let joint = matches!(operator, "joint" | "joint-guided");
    let cheap = if joint {
        cheap_frontier(puzzle, &one_step)
    } else {
        Recipes::new()
    };
    let mut roots: Vec<_> = puzzle
        .targets
        .iter()
        .copied()
        .collect::<BTreeSet<_>>()
        .into_iter()
        .collect();
    let shared_factors = shared_factors(&roots);
    let mut trials = Vec::new();
    for attempt in 0..work {
        let started = std::time::Instant::now();
        let before = best.as_ref().map(Vec::len);
        let mode = if joint {
            operator
        } else if pool.is_empty() || attempt == 0 {
            "construct"
        } else if !matches!(operator, "mixed" | "recipes") {
            operator
        } else if attempt % 5 == 0 {
            "construct"
        } else if attempt % 5 == 4 && pool.len() > 1 {
            "cross"
        } else {
            "cone"
        };
        let bias = SearchBias {
            offset: random.next(BASES.len()),
            one_step: &one_step,
            shared_factors: &shared_factors,
            cheap: &cheap,
            joint,
            short_recipes: operator == "recipes",
        };
        if attempt == 0 {
            roots.sort_unstable();
        } else {
            for i in (1..roots.len()).rev() {
                roots.swap(i, random.next(i + 1));
            }
        }
        let candidates = match mode {
            "joint" | "joint-guided" => {
                let mut frozen = Recipes::new();
                if !pool.is_empty() && attempt % 3 != 2 {
                    let original = &pool[random.next(pool.len())].1;
                    frozen = original.clone();
                    let mut hubs: Vec<_> = original.keys().copied().collect();
                    for _ in 0..hubs.len().min(12) {
                        let hub = hubs.swap_remove(random.next(hubs.len()));
                        let reduced = cut(&frozen, hub);
                        let lost = roots
                            .iter()
                            .filter(|&r| original.contains_key(r) && !reduced.contains_key(r))
                            .count();
                        if lost <= 8 {
                            frozen = reduced;
                        }
                        if (2..=8).contains(&lost) {
                            break;
                        }
                    }
                }
                joint_rebuild(puzzle, &frozen, &roots, bias, mode == "joint-guided")
            }
            "cross" => {
                let mut mixed = pool[0].1.clone();
                for (&value, &recipe) in &pool[random.next(pool.len())].1 {
                    if random.next(2) == 0 {
                        mixed.insert(value, recipe);
                    }
                }
                vec![mixed]
            }
            "cone" if !pool[0].1.is_empty() => {
                let original = &pool[random.next(pool.len())].1;
                let mut retained = original.clone();
                for _ in 0..(2 + random.next(7)) {
                    if retained.is_empty() {
                        break;
                    }
                    let node = *retained.keys().nth(random.next(retained.len())).unwrap();
                    retained = cut(&retained, node);
                    if roots
                        .iter()
                        .filter(|&r| original.contains_key(r) && !retained.contains_key(r))
                        .count()
                        >= 2
                    {
                        break;
                    }
                }
                rebuild(puzzle, &retained, roots.clone(), bias)
            }
            _ => rebuild(puzzle, &Recipes::new(), roots.clone(), bias),
        };
        for candidate in candidates {
            let Some(graph) = prune(puzzle, &candidate) else {
                continue;
            };
            if pool.iter().any(|(_, existing)| *existing == graph) {
                continue;
            }
            let Some(program) = emit(puzzle, &graph).or_else(|| emit_recomputed(puzzle, &graph))
            else {
                continue;
            };
            if best.as_ref().is_none_or(|best| program.len() < best.len()) {
                best = Some(program.clone());
            }
            pool.push((program.len(), graph));
            pool.sort_unstable();
            pool.truncate(5);
        }
        let saved = before
            .zip(best.as_ref().map(Vec::len))
            .map_or(0, |(a, b)| a - b);
        trials.push(Trial {
            operator: if operator == "recipes" {
                operator
            } else {
                mode
            },
            saved,
            micros: started.elapsed().as_micros() as u64,
            baseline: attempt == 0
                && incumbent.is_none()
                && matches!(operator, "mixed" | "construct" | "cone" | "cross"),
        });
    }
    Outcome {
        program: best,
        trials,
    }
}

#[cfg(test)]
mod shared_factor_tests {
    use super::{companion, shared_factors};

    #[test]
    fn companion_prefers_a_group_of_related_targets() {
        assert_eq!(companion(&[997, 201, 202, 404, 571]), Some(202));
        assert_eq!(companion(&[997]), None);
    }

    #[test]
    fn ranks_factors_shared_by_multiple_targets() {
        assert_eq!(shared_factors(&[101 * 17, 101 * 19, 101 * 23, 31]), [101]);
        assert!(shared_factors(&[6, 12, 19]).is_empty());
    }
}
