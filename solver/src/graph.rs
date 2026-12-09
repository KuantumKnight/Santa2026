use santa2026::{Instruction, Program, Puzzle, REGISTERS, evaluate};
use std::collections::{BTreeMap, BTreeSet};

#[derive(Clone, Copy, Debug, Eq, Ord, PartialEq, PartialOrd)]
pub struct Op(pub char, pub u64, pub u64);

impl Op {
    pub fn value(self, limit: u64) -> Option<u64> {
        let Self(op, a, b) = self;
        let x = u128::from(a);
        let y = u128::from(b);
        let value = match op {
            '+' => x + y,
            '-' if x > y => x - y,
            '*' => x * y,
            '/' if y != 0 && x % y == 0 => x / y,
            _ => return None,
        };
        (value > 0 && value <= u128::from(limit)).then_some(value as u64)
    }
}

pub type Recipes = BTreeMap<u64, Op>;

pub fn prune(puzzle: &Puzzle, graph: &Recipes) -> Option<Recipes> {
    fn visit(
        value: u64,
        starters: &BTreeSet<u64>,
        active: &mut BTreeSet<u64>,
        live: &mut Recipes,
        graph: &Recipes,
        limit: u64,
    ) -> Option<()> {
        if starters.contains(&value) || live.contains_key(&value) {
            return Some(());
        }
        if !active.insert(value) {
            return None;
        }
        let op @ Op(_, a, b) = *graph.get(&value)?;
        if op.value(limit) != Some(value) {
            return None;
        }
        visit(a, starters, active, live, graph, limit)?;
        visit(b, starters, active, live, graph, limit)?;
        active.remove(&value);
        live.insert(value, op);
        Some(())
    }

    let starters = puzzle.starting_values.iter().copied().collect();
    let mut live = Recipes::new();
    let mut active = BTreeSet::new();
    for &target in &puzzle.targets {
        visit(
            target,
            &starters,
            &mut active,
            &mut live,
            graph,
            puzzle.value_limit,
        )?;
    }
    Some(live)
}

pub fn schedule(puzzle: &Puzzle, graph: &Recipes, order: usize) -> Option<Program> {
    schedule_pinned(puzzle, graph, order, &BTreeSet::new())
}

fn schedule_pinned(
    puzzle: &Puzzle,
    graph: &Recipes,
    order: usize,
    pinned: &BTreeSet<u64>,
) -> Option<Program> {
    let mut consumers = BTreeMap::<u64, usize>::new();
    for &Op(_, a, b) in graph.values() {
        *consumers.entry(a).or_default() += 1;
        *consumers.entry(b).or_default() += 1;
    }
    let mut locations = BTreeMap::new();
    let mut free: BTreeSet<_> = (0..REGISTERS).collect();
    for (slot, &value) in puzzle.starting_values.iter().enumerate() {
        if (consumers.contains_key(&value) || pinned.contains(&value))
            && !locations.contains_key(&value)
        {
            locations.insert(value, slot);
            free.remove(&slot);
        }
    }
    let mut ready = BTreeSet::new();
    let mut waits = BTreeMap::new();
    let mut dependents = BTreeMap::<u64, Vec<u64>>::new();
    for (&value, &Op(_, a, b)) in graph {
        let mut missing = 0;
        for operand in [Some(a), (a != b).then_some(b)].into_iter().flatten() {
            if !locations.contains_key(&operand) {
                dependents.entry(operand).or_default().push(value);
                missing += 1;
            }
        }
        if missing == 0 {
            ready.insert(value);
        } else {
            waits.insert(value, missing);
        }
    }
    let mut group = BTreeMap::new();
    if order >= 8 {
        for (index, &target) in puzzle.targets.iter().enumerate() {
            let mut stack = vec![target];
            while let Some(value) = stack.pop() {
                if let Some(&Op(_, a, b)) = graph.get(&value)
                    && let std::collections::btree_map::Entry::Vacant(entry) = group.entry(value)
                {
                    entry.insert(index);
                    stack.extend([a, b]);
                }
            }
        }
    }
    let mut program = Program::new();
    while program.len() < graph.len() {
        let (&value, &Op(op, a, b)) = ready
            .iter()
            .map(|value| (value, &graph[value]))
            .max_by_key(|&(&value, &Op(_, a, b))| {
                let released = if a == b {
                    usize::from(consumers[&a] == 2 && !pinned.contains(&a))
                } else {
                    usize::from(consumers[&a] == 1 && !pinned.contains(&a))
                        + usize::from(consumers[&b] == 1 && !pinned.contains(&b))
                };
                let net = released as i32 - i32::from(consumers.contains_key(&value));
                let tie = match order {
                    0 => u64::MAX - value,
                    1 => value,
                    2 => consumers.get(&value).copied().unwrap_or(0) as u64,
                    _ => value
                        .wrapping_mul(0x9e3779b97f4a7c15)
                        .rotate_left(order as u32),
                };
                let locality = std::cmp::Reverse(group.get(&value).copied().unwrap_or(usize::MAX));
                if order == 8 {
                    (locality, net, std::cmp::Reverse(usize::MAX), tie)
                } else {
                    (std::cmp::Reverse(usize::MAX), net, locality, tie)
                }
            })?;
        let left = locations[&a];
        let right = locations[&b];
        for operand in [a, b] {
            let count = consumers.get_mut(&operand)?;
            *count -= 1;
            if *count == 0 {
                consumers.remove(&operand);
                if !pinned.contains(&operand) {
                    free.insert(locations.remove(&operand)?);
                }
            }
        }
        let dest = *free.first()?;
        if consumers.contains_key(&value) {
            locations.insert(value, dest);
            free.remove(&dest);
        }
        program.push(Instruction(op, left, right, dest));
        ready.remove(&value);
        for dependent in dependents.remove(&value).into_iter().flatten() {
            let missing = waits.get_mut(&dependent)?;
            *missing -= 1;
            if *missing == 0 {
                ready.insert(dependent);
            }
        }
    }
    evaluate(puzzle, &program).ok()?;
    Some(program)
}

pub fn emit(puzzle: &Puzzle, graph: &Recipes) -> Option<Program> {
    (0..8).find_map(|order| schedule(puzzle, graph, order))
}

pub fn emit_grouped(puzzle: &Puzzle, graph: &Recipes) -> Option<Program> {
    (8..10).find_map(|order| schedule(puzzle, graph, order))
}

// Replay a graph per target when its combined live set cannot be scheduled.
pub fn emit_recomputed(puzzle: &Puzzle, graph: &Recipes) -> Option<Program> {
    let mut output = Program::new();
    let mut registers = [None; REGISTERS];
    for (slot, &value) in puzzle.starting_values.iter().enumerate() {
        registers[slot] = Some(value);
    }
    let pinned: BTreeSet<_> = puzzle.starting_values.iter().copied().collect();
    let mut covered = pinned.clone();
    for &target in &puzzle.targets {
        if covered.contains(&target) {
            continue;
        }
        let local = Puzzle {
            id: puzzle.id.clone(),
            starting_values: registers.iter().flatten().copied().collect(),
            targets: vec![target],
            value_limit: puzzle.value_limit,
            registers: REGISTERS,
        };
        let live = prune(&local, graph)?;
        let part = (0..8).find_map(|order| schedule_pinned(&local, &live, order, &pinned))?;
        let mut slots: Vec<_> = (0..REGISTERS).filter(|&i| registers[i].is_some()).collect();
        slots.extend((0..REGISTERS).filter(|&i| registers[i].is_none()));
        for Instruction(op, a, b, dst) in part {
            let (a, b, dst) = (slots[a], slots[b], slots[dst]);
            let value = Op(op, registers[a]?, registers[b]?).value(puzzle.value_limit)?;
            registers[dst] = Some(value);
            covered.insert(value);
            output.push(Instruction(op, a, b, dst));
        }
        if output.len() > santa2026::MAX_STEPS {
            return None;
        }
    }
    evaluate(puzzle, &output).ok()?;
    Some(output)
}
