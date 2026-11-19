"""Сохранённая форма и Python запускают одну постановку L1 без повторного JSON задачи."""


def saved_definition(system):
    value = system.to_dict()
    value["name"] = "search-from-form"
    value["data"]["optimization"] = {
        "variables": [
            {
                "name": "Длительность",
                "bounds": [20.0, 25.0],
                "step": 5.0,
                "targets": [{"path": ["observations", 0, "duration_s"]}],
            }
        ],
        "parameters": {"generations": 1, "population": 4},
        "repair_limit": 0,
    }
    return value

__test__ = False
