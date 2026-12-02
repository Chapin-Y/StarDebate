"""StarDebate ★ 扩展包依赖算法
============================================================================
纯 Python（仅 stdlib），不依赖 Qt / 项目其他模块，可在启动器最早期使用。

提供：
  - topo_order(ids, deps, priority)  拓扑排序（依赖先于被依赖者加载）
  - find_cycles(deps)                循环依赖检测
  - compute_dependents(root, deps)   递归计算会受影响的依赖者
  - find_conflicts(overrides)        覆盖目标冲突检测
  - build_tree_layout(root, deps)    依赖树层级布局（供 QGraphicsView 绘图）
============================================================================
"""


def topo_order(ids, deps, priority=None):
    """按依赖关系做拓扑排序，依赖项排在被依赖项之前。

    Args:
        ids: 参与排序的 id 列表（决定同层顺序）
        deps: {id: [依赖 id, ...]}，依赖不在 ids 中的会被忽略
        priority: 可选的 {id: int}，同层排序权重（小者优先）；缺省按 ids 顺序

    Returns:
        list[str]：排序后的 id 列表；存在循环依赖时，未排入的节点按原顺序追加在末尾
    """
    id_set = [i for i in ids if i in deps or True]
    index = {i: n for n, i in enumerate(ids)}
    prio = priority or {}

    def sort_key(i):
        return (prio.get(i, 0), index.get(i, 1 << 30))

    # 只保留参与排序的依赖边
    edges = {i: [d for d in deps.get(i, []) if d in index] for i in ids}
    indeg = {i: len(edges[i]) for i in ids}
    # 反向边：被依赖者 -> 依赖者
    children = {i: [] for i in ids}
    for i in ids:
        for d in edges[i]:
            children[d].append(i)

    ready = sorted([i for i in ids if indeg[i] == 0], key=sort_key)
    result = []
    while ready:
        cur = ready.pop(0)
        result.append(cur)
        for child in children.get(cur, []):
            indeg[child] -= 1
            if indeg[child] == 0:
                ready.append(child)
        ready.sort(key=sort_key)

    # 循环依赖中的节点无法进入结果，按原顺序追加（由调用方单独处理）
    if len(result) < len(ids):
        result.extend([i for i in ids if i not in set(result)])
    return result


def find_cycles(deps):
    """检测有向图中的循环依赖（Tarjan 强连通分量简化版：DFS 回边）。

    Args:
        deps: {id: [依赖 id, ...]}

    Returns:
        list[list[str]]：每个循环的节点列表（已去重，长度 >= 2 或自引用）
    """
    nodes = list(deps.keys())
    node_set = set(nodes)
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {n: WHITE for n in nodes}
    stack = []
    cycles = []
    seen = set()

    def dfs(node):
        color[node] = GRAY
        stack.append(node)
        for nxt in deps.get(node, []):
            if nxt not in node_set:
                continue
            if color[nxt] == GRAY:
                # 找到回边：截取栈中从 nxt 到当前的路径
                try:
                    start = stack.index(nxt)
                except ValueError:
                    start = 0
                cycle = stack[start:]
                key = tuple(sorted(cycle))
                if key not in seen:
                    seen.add(key)
                    cycles.append(list(cycle))
            elif color[nxt] == WHITE:
                dfs(nxt)
        stack.pop()
        color[node] = BLACK

    for n in nodes:
        if color[n] == WHITE:
            dfs(n)
    return cycles


def compute_dependents(root, deps):
    """递归计算直接/间接依赖 root 的所有扩展 id（BFS，含多层）。

    Args:
        root: 被禁用的扩展 id
        deps: {id: [依赖 id, ...]}

    Returns:
        list[str]：按 BFS 层级顺序排列的依赖者（不含 root 自身）
    """
    # 反向索引：被依赖者 -> 依赖者
    reverse = {}
    for ext_id, dep_list in deps.items():
        for dep in dep_list:
            reverse.setdefault(dep, []).append(ext_id)

    result = []
    visited = {root}
    queue = [root]
    while queue:
        cur = queue.pop(0)
        for child in reverse.get(cur, []):
            if child in visited:
                continue
            visited.add(child)
            result.append(child)
            queue.append(child)
    return result


def find_conflicts(overrides_by_id):
    """检测多个扩展之间是否覆盖同一个本体文件。

    Args:
        overrides_by_id: {ext_id: [target, ...]}，target 已标准化为正斜杠相对路径

    Returns:
        list[dict]：每项 {"target": 路径, "owners": [ext_id, ...]}，仅包含冲突项
    """
    target_owners = {}
    for ext_id, targets in overrides_by_id.items():
        for t in targets:
            target_owners.setdefault(t, []).append(ext_id)
    conflicts = []
    for target, owners in target_owners.items():
        if len(owners) > 1:
            conflicts.append({"target": target, "owners": list(owners)})
    return conflicts


def build_tree_layout(root, deps):
    """构建依赖树层级布局，用于思维导图绘制。

    Args:
        root: 根节点 id（被禁用的扩展）
        deps: {id: [依赖 id, ...]}

    Returns:
        dict:
            {
              "levels": [[id, ...], ...],   # 第 0 层为 [root]
              "edges": [(parent, child), ...],
              "order": [id, ...],
            }
        同一节点被多个父节点依赖时只出现一次（取最浅层），边仍完整保留。
    """
    reverse = {}
    for ext_id, dep_list in deps.items():
        for dep in dep_list:
            reverse.setdefault(dep, []).append(ext_id)

    level_of = {root: 0}
    levels = [[root]]
    edges = []
    queue = [root]
    while queue:
        cur = queue.pop(0)
        cur_level = level_of[cur]
        for child in reverse.get(cur, []):
            if child not in level_of:
                level_of[child] = cur_level + 1
                while len(levels) <= cur_level + 1:
                    levels.append([])
                levels[cur_level + 1].append(child)
                queue.append(child)
            edges.append((cur, child))

    order = [n for lv in levels for n in lv]
    return {"levels": levels, "edges": edges, "order": order}
