from functools import lru_cache
from .contracts import Hit, Retrieval, visible_listing
from .postings import Postings, domain_lane, rank_fuse
from ..primitives import Problem, decode, stable


@lru_cache(maxsize=12)
def catalog_slice(number, seal, feed):
    return Postings(decode(feed))


def collect_hits(rows, dictionary, latest, budget):
    if not rows or not dictionary.positive:
        return (),dict.fromkeys(('lexical','facet','domain'),0)
    document_set = catalog_slice(latest.number,latest.stamp,stable(rows))
    unmasked = document_set.eligible(dictionary.excluded)
    terms = dictionary.positive
    indexed = document_set.lexical(terms,unmasked)
    nearby = document_set.secondary(terms,unmasked)
    labeled = domain_lane(document_set,dictionary,indexed.keys()|nearby.keys())
    # 只拿原话（未经扩写）跑一遍稀疏召回：这些通道在截断时有保护位，
    # 扩词铺得再开也不会把原话证据冲掉。
    verbatim = document_set.lexical(dictionary.verbatim,unmasked) if dictionary.verbatim else {}
    anchors = tuple(sorted(verbatim,key=lambda name:(-verbatim[name],name)))
    lane_data = {'lexical':indexed,'facet':nearby,'domain':labeled}
    ledger, rescued = rank_fuse(lane_data,budget,anchors)
    ordered = sorted(ledger,key=lambda item:(-ledger[item][0],item))
    compact = tuple(Hit(document_set.documents[item],*ledger[item],document_set.matched(item,terms),latest.number) for item in ordered)
    route_counts = {side:len(available) for side,available in lane_data.items()}
    route_counts['verbatim'] = rescued
    return compact,route_counts


def retrieve(intent, edition, frame, live):
    versions = {intent.edition,edition.number,live.edition}
    if len(versions)!=1 or intent.stamp!=edition.stamp:
        raise Problem('RETRIEVAL_VERSION_CHANGED',status=409)
    rows = [edition.rows[name] for name in sorted(edition.rows)
            if visible_listing(edition.rows[name],frame.actor,frame.at,live.states.get(name))]
    found,sizes = collect_hits(rows,intent,edition,max(16,frame.size*4))
    return Retrieval(edition.number,edition.stamp,found,len(rows),sizes)
