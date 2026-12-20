"""Training §§24–26: sparse graph attention, hierarchical pointer, vector heads.

Физические ограничения учитываются в признаках и масках допустимых действий. Ни один neural output не
заменяет GDS/checker/SOAP. Encoder O(E), без скрытой N×N attention матрицы.
PyTorch импортируется только при явном использовании training/inference.
"""

import math

import torch
from torch import nn

from planner.errors import PlannerError
from planner.plugins.training.graph_transformer.model.graph import (
    EDGE_FEATURES,
    NODE_FEATURES,
    STATE_FEATURES,
)

PRODUCTION_ARCHITECTURE = {"hidden_size": 256, "layers": 6, "attention_heads": 8, "feedforward_size": 16384, "dropout": .1}
SMOKE_ARCHITECTURE = {"hidden_size": 128, "layers": 4, "attention_heads": 8, "feedforward_size": 512, "dropout": .1}


class SparseAttentionLayer(nn.Module):
    """Scaled dot-product attention только по directed edge list с edge bias."""

    def __init__(self, hidden, heads, feedforward, dropout):
        super().__init__()
        self.heads, self.width = heads, hidden // heads
        self.norm1, self.norm2 = nn.LayerNorm(hidden), nn.LayerNorm(hidden)
        self.qkv = nn.Linear(hidden, 3 * hidden)
        self.edge_bias = nn.Linear(len(EDGE_FEATURES), heads, bias=False)
        self.output = nn.Linear(hidden, hidden)
        self.ff = nn.Sequential(nn.Linear(hidden, feedforward), nn.GELU(), nn.Dropout(dropout), nn.Linear(feedforward, hidden))
        self.dropout = nn.Dropout(dropout)

    def forward(self, nodes, edges, attributes):
        """Stable segmented softmax; memory зависит от числа edges, а не всех пар."""
        count, hidden = nodes.shape
        query, key, value = self.qkv(self.norm1(nodes)).view(count, 3, self.heads, self.width).unbind(dim=1)
        source, target = edges[:, 0], edges[:, 1]
        logits = (query[target] * key[source]).sum(-1) / math.sqrt(self.width) + self.edge_bias(attributes)
        indices = target[:, None].expand_as(logits)
        maxima = logits.new_full((count, self.heads), -torch.inf)
        maxima.scatter_reduce_(0, indices, logits, reduce="amax", include_self=True)
        numerator = (logits - maxima[target]).exp()
        denominator = logits.new_zeros((count, self.heads))
        denominator.index_add_(0, target, numerator)
        attention = self.dropout(numerator / denominator[target])
        messages = attention[:, :, None] * value[source]
        aggregate = nodes.new_zeros((count, self.heads, self.width))
        aggregate.index_add_(0, target, messages)
        nodes = nodes + self.dropout(self.output(aggregate.reshape(count, hidden)))
        return nodes + self.dropout(self.ff(self.norm2(nodes)))


class PlannerNetwork(nn.Module):
    """Общий encoder, отдельные L2 policy/value, L1 value и модель времени.

    Вспомогательный l1_proposal не является DeltaDecisionVector из §29:
    learned L1 сейчас использует value/ranking, мутации создаёт pymoo.
    """

    def __init__(self, architecture, type_vocabulary, regression_heads):
        super().__init__()
        config = dict(architecture)
        hidden, layers, heads, ff = (int(config[key]) for key in ("hidden_size", "layers", "attention_heads", "feedforward_size"))
        if not (32 <= hidden <= 512 and 1 <= layers <= 12 and 1 <= heads <= 16 and hidden % heads == 0 and hidden <= ff <= 32768):
            raise PlannerError("MODEL_ARCHITECTURE_INVALID", "Архитектура вне поддерживаемого диапазона размеров")
        if not 0 <= config["dropout"] < 1 or len(type_vocabulary) > 4096 or len(regression_heads) > 256:
            raise PlannerError("MODEL_ARCHITECTURE_INVALID", "Неверные dropout, vocabulary или число heads")
        self.architecture, self.type_vocabulary, self.regression_heads = config, list(type_vocabulary), list(regression_heads)
        self.input = nn.Linear(len(NODE_FEATURES), hidden)
        self.types = nn.Embedding(len(type_vocabulary) + 1, hidden)
        self.state_input = nn.Sequential(nn.Linear(2 * len(STATE_FEATURES), hidden), nn.GELU(), nn.Linear(hidden, hidden))
        self.layers = nn.ModuleList([SparseAttentionLayer(hidden, heads, ff, config["dropout"]) for _ in range(layers)])
        self.bos, self.eos = nn.Parameter(torch.zeros(hidden)), nn.Parameter(torch.zeros(hidden))
        nn.init.normal_(self.bos, std=.02)
        nn.init.normal_(self.eos, std=.02)
        self.prefix = nn.GRU(hidden, hidden, batch_first=True)
        self.query = nn.Linear(3 * hidden, hidden)
        self.key, self.group_key = nn.Linear(hidden, hidden), nn.Linear(hidden, hidden)
        self.l2_value = nn.Sequential(nn.Linear(3 * hidden, hidden), nn.GELU(), nn.Linear(hidden, 2 + len(regression_heads)))
        self.l1_value = nn.Sequential(nn.Linear(3 * hidden, hidden), nn.GELU(), nn.Linear(hidden, 2 + len(regression_heads)))
        self.l1_proposal = nn.Sequential(nn.Linear(2 * hidden, hidden), nn.GELU(), nn.Linear(hidden, 2))

    def encode(self, graph):
        """Static graph вычисляется один раз на episode и переиспользуется decoder."""
        nodes = self.input(graph["nodes"]) + self.types(graph["types"])
        for layer in self.layers:
            nodes = layer(nodes, graph["edges"], graph["edge_features"])
        return nodes

    def forward(self, graph, states, previous_actions, masks=None, *, encoded=None):
        """Teacher forcing по всей последовательности без физических копий prefix.

previous_actions содержит уже выбранные goal indices. Для T+1 states первый
input BOS, остальные — эти T целей. EOS имеет индекс goal_count.
"""
        count = graph["goal_count"]
        if len(previous_actions) + 1 != len(states) or (masks is not None and (
                masks.dtype != torch.bool or masks.shape != (len(states), count + 1)
                or not masks.any(dim=1).all())):
            raise PlannerError("POLICY_MASK_INVALID", "Каждый prefix требует булеву маску с разрешённым действием/EOS")
        encoded = self.encode(graph) if encoded is None else encoded
        choices = torch.cat([encoded[:count], self.eos[None, :]], dim=0)
        previous = torch.cat([self.bos[None, :], choices[previous_actions]], dim=0)
        global_state = encoded[graph["global_node"]]
        history, _ = self.prefix(previous[None, :, :], global_state[None, None, :])
        context = torch.cat([history[0], self.state_input(states), global_state.expand(len(states), -1)], dim=-1)
        proposal = self.l1_proposal(torch.cat([encoded[:count], global_state.expand(count, -1)], dim=1))
        result = {"l2_values": self.l2_value(context), "l1_values": self.l1_value(context),
                  "start_fraction_mean": proposal[:, 0].sigmoid(),
                  "start_fraction_log_scale": proposal[:, 1].clamp(-8., 2.)}
        # Infeasible episodes нужны value heads даже при пустой hard mask.
        # В этом режиме policy вообще не вычисляется и запреты не снимаются.
        if masks is None:
            return result
        query = self.query(context)
        candidate_logits = query @ self.key(choices).T / math.sqrt(query.shape[-1])
        # Сначала тип/группа цели, затем цель внутри группы; invalid group тоже
        # исключается до softmax. Group probabilities суммируются точно в 1.
        group_ids = graph["groups"]
        unique_groups = torch.unique(group_ids, sorted=True)
        group_embeddings = torch.stack([choices[group_ids == group].mean(dim=0) for group in unique_groups])
        group_logits = query @ self.group_key(group_embeddings).T / math.sqrt(query.shape[-1])
        group_mask = torch.stack([masks[:, group_ids == group].any(dim=1) for group in unique_groups], dim=1)
        group_logp = torch.log_softmax(group_logits.masked_fill(~group_mask, -torch.inf), dim=1)
        log_probability = torch.full_like(candidate_logits, -torch.inf)
        for column, group in enumerate(unique_groups):
            selected = group_ids == group
            local_mask = masks[:, selected]
            local_logits = candidate_logits[:, selected].masked_fill(~local_mask, -torch.inf)
            # Строки целиком запрещённой группы не участвуют в softmax, иначе NaN
            # попал бы в backward, даже если итоговый logit затем маскируется.
            safe = torch.where(group_mask[:, column, None], local_logits, torch.zeros_like(local_logits))
            values = torch.log_softmax(safe, dim=1) + group_logp[:, column, None]
            log_probability[:, selected] = values.masked_fill(~local_mask, -torch.inf)
        return result | {"policy_log_probability": log_probability}


def tensor_graph(graph, normalization, vocabulary, device="cpu"):
    """Нормированные признаки и sparse edges; неизвестный тип отклоняется до tensor."""
    mapping = {name: index + 1 for index, name in enumerate(vocabulary)}
    if set(graph["node_types"]) - mapping.keys():
        raise PlannerError("MODEL_TYPE_OOD", "Неизвестный action/resource type требует fallback до encoder")

    def normalized(rows, key):
        """Нормировка использует только train manifest и не обрезает OOD значения."""
        values = torch.tensor(rows, dtype=torch.float32, device=device)
        stats = normalization[key]
        return (values - values.new_tensor(stats["mean"])) / values.new_tensor(stats["scale"])

    names = sorted(set(graph["goal_groups"]))
    groups = [names.index(name) for name in graph["goal_groups"]] + [len(names)]
    return {"nodes": normalized(graph["node_features"], "node"),
            "types": torch.tensor([mapping.get(name, 0) for name in graph["node_types"]], dtype=torch.long, device=device),
            "edges": torch.tensor(graph["edges"], dtype=torch.long, device=device),
            "edge_features": normalized(graph["edge_features"], "edge"),
            "groups": torch.tensor(groups, dtype=torch.long, device=device),
            "global_node": graph["global_node"], "goal_count": len(graph["goal_ids"])}


def tensor_states(states, normalization, device="cpu"):
    """Общий format state/missing flags, с зафиксированной train нормировкой."""
    values = torch.tensor(states, dtype=torch.float32, device=device)
    stats = normalization["state"]
    return (values - values.new_tensor(stats["mean"])) / values.new_tensor(stats["scale"])
