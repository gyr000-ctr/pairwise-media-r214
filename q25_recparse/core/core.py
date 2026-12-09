
"""混合记录流的流式解析（现象：按网络分片切开后条目时多时少、汇总对不上）。

线格式与错误码表见 cases.py 的模块说明；错误码 40001 类型与长度矛盾、
40002 声明长度小于最小 payload、40003 超过 65536 字节上限、40004 crc32 不符，
同一记录命中多条时按 40001、40002、40003、40004 的顺序取第一条报出。
输入结束时不足一条完整记录的尾部字节直接丢弃，不报错。
"""

_STATS = {"bytes": 0, "staging": 0, "records": 0}


def reset_stats():
    _STATS["bytes"] = 0
    _STATS["staging"] = 0
    _STATS["records"] = 0


def stats():
    """返回本模块的计数器：已消费字节数、暂存区峰值字节数、已提交记录数。"""
    return dict(_STATS)


def parse(chunks):
    """chunks: 可迭代的字节片段（任意切分）。

    返回 {"n", "fixed", "variable", "value_sum", "id_xor", "ext"}：
    记录条数、定长条数、变长条数、数值之和、编号异或、扩展字节总数。
    """
    raise NotImplementedError
