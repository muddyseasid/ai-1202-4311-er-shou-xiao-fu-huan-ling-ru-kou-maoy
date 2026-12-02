from dataclasses import dataclass, field

from ..primitives import Problem, integer, key, text, vector


@dataclass(frozen=True)
class Edition:
    number: int = 0
    stamp: str = 'empty'
    written_at: int = 0
    rows: dict = field(default_factory=dict)
    aliases: tuple = ()
    tombstones: dict = field(default_factory=dict)
    scoped: dict = field(default_factory=dict)

    def payload(self):
        return {'rows': self.rows, 'aliases': list(self.aliases),
                'tombstones': self.tombstones, 'scoped': self.scoped}


from itertools import combinations
import unicodedata


def _scope_token(value, field, allowed):
    parsed = key(value, field)
    if parsed not in allowed:
        raise Problem('ALIAS_SCOPE_OUT_OF_DOMAIN', field)
    return parsed


def alias_entries(data):
    dictionary = []
    for record in vector(data,'aliases',80):
        if not isinstance(record,dict):
            raise Problem('ALIAS_OBJECT_REQUIRED','aliases')
        phrases = {part:text(record.get(part),part,70) for part in ('term','target')}
        market = key(record.get('locale','any'),'locale')
        # 同一俗称在初中和高中、不同互斥层可以指向不同通道，作用域参与消歧身份。
        grade = _scope_token(record.get('grade','any'),'grade',{'any','jr','sr'})
        # 互斥层名称来自业务目录（如 counter），这里只做标识符格式校验；'any' 表示通配。
        allocation = key(record.get('allocation','any'),'allocation')
        start = integer(record.get('from',0),'from')
        stop = integer(record.get('until',4_102_444_800),'until')
        if start>=stop:
            raise Problem('EMPTY_ALIAS_WINDOW','aliases')
        rank = integer(record.get('priority',0),'priority',0,100)
        identity = (unicodedata.normalize('NFKC',phrases['term']).casefold(),market,grade,allocation,rank)
        line = dict(phrases,locale=market,grade=grade,allocation=allocation,priority=rank,
                    **{'from':start,'until':stop})
        dictionary.append((identity,line))
    # 仅当词条、语言、学段、互斥层与优先级全部相同时，时间窗重叠才是冲突；
    # 不同消歧层的同名俗称允许并存。
    for (kind,left),(other,right) in combinations(dictionary,2):
        intersects = left['from'] < right['until'] and right['from'] < left['until']
        if kind == other and intersects:
            raise Problem('OVERLAPPING_ALIASES','aliases')
    return tuple(line for _,line in dictionary)
