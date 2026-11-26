def node_for(uid):
    """非负用户 ID 按奇偶分片，保证同一用户的记录集中在一个节点。"""
    if isinstance(uid, bool):
        raise ValueError("用户 ID 必须是非负整数")
    if isinstance(uid, str) and uid.isascii() and uid.isdigit():
        uid = int(uid)
    if not isinstance(uid, int) or uid < 0:
        raise ValueError("用户 ID 必须是非负整数")
    return "A" if uid % 2 == 0 else "B"
