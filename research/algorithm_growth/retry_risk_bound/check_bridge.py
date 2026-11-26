"""Необходимая серия отказов для превышения в опубликованном годовом пилоте."""

from research.algorithm_growth.dynamic_execution_risk.run import START, transition


def main():
    states = {(START, 0, 0)}
    for _ in range(12):
        updated = set()
        for state, last_run, longest_run in states:
            for restricted in (False, True):
                current_run = last_run + 1 if restricted else 0
                action = transition(state, (restricted, restricted), trigger=4, sale_cost=1)
                for successor, probability in action.branches:
                    if probability:
                        updated.add((successor, current_run, max(longest_run, current_run)))
        states = updated
    violations = [longest_run for state, _, longest_run in states if state.loss > 10]
    if len(states) != 1522 or len(violations) != 447 or min(violations) != 3:
        raise SystemExit("Изменился граф исходного 12-месячного пилота")
    print("1 522 конечных состояния, 447 превышений, минимальная серия равна 3")


if __name__ == "__main__":
    main()
