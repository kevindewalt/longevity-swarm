"""Pinned private library releases over the signed operator route."""
import base64
import json
import zlib

from starlette.responses import JSONResponse

from foundation.auth import now
from swarm.commons import key, require


MANIFEST = {
 "base": "d94e193ce1c646ab88905381dec55bf77e2c615ae2ad3b39a27078db185f1853",
 "digest": "f2d107f4064e4ae990393b922c6c936350de4bcff5feae9b8b9e23ed7bb1d618",
 "after": "737349555e703349fdef4073bab6cd1d0378712b479b74466fdde45a158bfb11",
 "count": 3243,
 "library": 3228,
 "added": 15,
 "size": 840228,
 "parts": [
  "79b4b4e0468bfdf3426a1e9d602f3d4223b912ef20091b2805be1a7f7ed41be1",
  "ad9e0edd9deac25c00ac472e2c7510858281947f331dde042e3e322a025bba7c",
  "676de362a09e18f1792be7258b7ec40a6090cdfab1127ef08f53b4b8c016caae",
  "602b50a60b37e88c2abb805a744079f94959c75d14a8908ab91fad0b3626f9b5",
  "599e71be33212abc16fb4444ff2f70ca9c8a1d2497d4ef8eec498552b182a1a1",
  "c3fa8d5ee8bba5a85b4c479888eb6bbc4339f37dbd5e7ed49ee0ce886d7f5733",
  "5be5610088a79a251e504e967af2dec609759658200e01a3869542b09b5d45e1",
  "241132b730fddee921fa941a22f795acf4357d9d72945f0c2909fc81328d0013"
 ]
}


REPORTS = {
 "base": "737349555e703349fdef4073bab6cd1d0378712b479b74466fdde45a158bfb11",
 "digest": "94fef99ea9ff70a7770951084d97f99411652d7bee8788f10f7d3f6978a07279",
 "after": "3480a392f11416af76abbf80948974bc40e560a4676676d80c35efe3875677e6",
 "count": 34,
 "library": 32,
 "added": 2,
 "size": 15476,
 "parts": [
  "8d704affc3c17dd810ce644200f650ebd8263a316d579d92a0ac8f82094cd1e0"
 ]
}


LAUNCH = {
 "base": "3480a392f11416af76abbf80948974bc40e560a4676676d80c35efe3875677e6",
 "after": "3e689359cc88a7da8e68d3b04f5e334d7240cca9ac77cf2ad93449ee0507949b",
 "count": 146,
 "digest": "58398ad9839c1f1837325711cb501f97a5a9fb60647d7cf3cc0fc60da24c8f47",
 "size": 117069,
 "parts": [
  "6fc0f72378ff55ed0a1e746f11853ca19219ba0977bdc776daeb5b76d5bd7515",
  "0de3c30063500bb39e58adf3f2c1ab91c6120696c7a8eb5d19ad4f0817a38e00"
 ]
}


EXTENSION = {
 "base": "3e689359cc88a7da8e68d3b04f5e334d7240cca9ac77cf2ad93449ee0507949b",
 "after": "222c9e4003bf40839c3a1ec2957c11deada4fba60c31d9396db806f18b829fb1",
 "count": 3371,
 "digest": "40378fe128c31b996bd1b98b36bc707791bcdf5657bf1af5a3e175748921fd5c",
 "size": 1509072,
 "parts": [
  "f5a9ef09350e8db32d3b49d09d8b3669d4ce97b958326703a5f54b816841e961",
  "aa2d982ad358ac915941e1d25b388244824f7a19c90dee3634b83ac1ad3c6fbd",
  "3a2fbc837f43b031b5eab2f77fccdce992227fef0e8a308aec6d1a2d918b55d4",
  "6c74f14d677e3c702723700d43d8dc5b015816225c8638953d007c8083fd96e1",
  "74c0a208a9bdfdff21c387cf581b3182230d4411074826125f8fd5ef12798dfd",
  "55b1b002346b4fa30d7713d9f5f9e3ffc7ada93c527024aae8674c84ba2920e4",
  "eb213a1c4d019d0e5cdf68de1f6aff2c49c101f45177b266e813a2aba155dba1",
  "4d9e5696c7af30e546ee4a203a69c96a41318c4ee14265a72c5ae040551984a2",
  "bbbf7b2bebbe48ed255256a41db4ea1681d3e01150a33f6eb356bc1f00ce4be3",
  "8e8a9f4e5ebafe85d19be9f13b70ad958a1a23fe37748154b74f717caa3b410f",
  "209b90e7faef58289767f8adaa79d4e72f410d3fb5a8b8a3eeae098e9f09f37b",
  "690dc3c7d147af003e21e47bf492137d4f4d24ade969595f17098496028a6a71",
  "c6bdf51cf49566c95f0d7a12917557ef6e6ec93379d6fda8d1174fc314d7fe9a",
  "8aa3be1c11116b53e77c4a066dc3bca6eb6ce52b9aa1a0410dece2620013910c",
  "3bd8584be161bcc0af53eed55b6886883b5d0b1e06df809e9c705b40d719357c",
  "8619cb5ae26a54031e6c0faa6602f7958260cc65971ded7feeceff5adbf540e7",
  "5250f93a7aaa99dda6c7b988f922118ebcaaa6a6729f43cf7a1456ac0eac436e"
 ]
}


CONTRAST = {
 "base": "222c9e4003bf40839c3a1ec2957c11deada4fba60c31d9396db806f18b829fb1",
 "after": "be08dfe70f841e9d11741169299a674b40d146342f0bef7728180f601d6d22d6",
 "count": 8,
 "digest": "1c2fede37d3de8cb23e3408ba83f07584082152372af8dbd4fb9beb16bb499c7",
 "size": 5800,
 "parts": [
  "6ed8d1549abd57cb971c83807e22fd6255dea113cff1daeee141f1c7ce7e258d"
 ]
}


DEPTH = {
 "base": "be08dfe70f841e9d11741169299a674b40d146342f0bef7728180f601d6d22d6",
 "after": "4dbb8a4de081b3bcf1c3257b6dd2189e09755f6bd18e118dc0f04b5a574c3ebf",
 "count": 18,
 "digest": "e3b3438a09456c5184fa654d5bbb0a9d008bae5121d28d8b00b97c21e14e26c0",
 "size": 19889,
 "parts": [
  "8495197de309198a6a8e08642dea5b889a1d0fd20867ca9f9187cc549d2cce84"
 ]
}


DISCLOSURES = {
 "base": "4dbb8a4de081b3bcf1c3257b6dd2189e09755f6bd18e118dc0f04b5a574c3ebf",
 "after": "d2e58110c98eb95d3f3aeb85ffe9e82ae0d965cdff5de370e546db8ab463afba",
 "count": 6,
 "digest": "be852c77b675b02b29056b026cf03c9fd18c1ddcf12fc33eb70add15420c1b0e",
 "size": 11763,
 "parts": [
  "d0501f7111662da1a709b6e0d17442e1816ca68e8f742e641f42dd03e3e7cee7"
 ]
}


RESEARCH = {
 "base": "d2e58110c98eb95d3f3aeb85ffe9e82ae0d965cdff5de370e546db8ab463afba",
 "after": "929eb6c526ff83271e8532ac292babed984cfa6b07f6b6e05f5725bb20c942c5",
 "count": 129,
 "digest": "c35a198f951798b61cfb0c10712c1219dc65837076dda261b29a157cd183978d",
 "size": 100840,
 "parts": [
  "812d08e1d2b611e5060940b0b43afddfbf4d81e540fd1bf2b6a3affb518daac7",
  "6c3115bbe9876edf61dc5034a5fa102a575fe794b5925542b90d1a1852990508",
  "9db3c5b3628b24f1aed540342095108f2aa66f9530864c42635e764a9b4aadec",
  "d096ad0e13f8f9f8dd311d05a4ab3ba28154e88b1f4d204f6db3ebaa3d90196d"
 ]
}


EVIDENCE = {
 "base": "929eb6c526ff83271e8532ac292babed984cfa6b07f6b6e05f5725bb20c942c5",
 "after": "6ba3ffd097e18c8b33df5751ea126a3773be0d91987e9d39d3f1c09302f48be2",
 "count": 29,
 "digest": "e230c3e4433caec90d879a24878afd2c6c77546d99c0c3171f09e8d4630aacb8",
 "size": 20148,
 "parts": [
  "26535d08c229b192a475d12375a5591c2969dd5d66266041daad0338db33fb00"
 ]
}


FOUNDATIONS = {
 "base": "6ba3ffd097e18c8b33df5751ea126a3773be0d91987e9d39d3f1c09302f48be2",
 "after": "328c8dc1667ff08230cc631348e368882d5d4f9fb19dcc40c39be4a226419e79",
 "count": 214,
 "digest": "149ecebd2c8f9b4d8b40cff6eb4d41cec77b9d5c34dac9a22e35c891f321e75d",
 "size": 162003,
 "parts": [
  "361243a40bc4d0277055bcbe663b258da603d28ac758b21fe250095ab716d7ce",
  "f4bfba5fb5cde4f124a51ee2166370f7870beb2fdd65b38d77a8db77cc592e68",
  "6ba4b6e917028eceaa816256608ec16d91d411f631bc54c1b81ae0011be6c8b7",
  "f44365d4b2025a93ce536511cdbd9ddaba1f259729cb29327e32688dbf48a646",
  "0d7c228330bce7f0ff35b00f2d01024b2342885abac056a69949055e65c4a5fd",
  "e604917da5cc482990eac6fc8e451cb7cfe5c9e271b492cf63c172fea91e3509"
 ]
}


PUBLIC_WORK = {
 "base": "328c8dc1667ff08230cc631348e368882d5d4f9fb19dcc40c39be4a226419e79",
 "after": "2aa1cbb8f1ba73e77130a4254bbb0465fcefbc9216208454e97b8791c6002cea",
 "count": 53,
 "digest": "125a2bec3ddaaf406dce8826126d0b4c1e9bbaaf879a47c5009f079e9d076732",
 "size": 38222,
 "parts": [
  "244eccee24976d70fe16c6bba2c66b4824f0e0556a69b2ed5bdb3b6a972183c1",
  "c40552e7b556d19187dec35d4e6ac55e4d838be68de58ee13ddcb5a712fdbfa2"
 ]
}


def accept(db, part):
    tag_id = key(part) if isinstance(part, str) else None
    m = next((release for release in (MANIFEST, REPORTS, LAUNCH, EXTENSION, CONTRAST, DEPTH, DISCLOSURES, RESEARCH, EVIDENCE, FOUNDATIONS, PUBLIC_WORK) if tag_id in release["parts"]), None)
    if m is None:
        return JSONResponse({}, 409)
    done = db.get("release", m["digest"])
    if done:
        return JSONResponse(done)
    if db.head()["edition"] != m["base"]:
        return JSONResponse({}, 409)
    db.put("library_part", key(part), part, now() + 3600)
    parts = [db.get("library_part", tag) for tag in m["parts"]]
    if None in parts:
        return JSONResponse({"waiting": parts.count(None)})
    require([key(p) for p in parts] == m["parts"], "Changed library input")
    raw = zlib.decompress(base64.b64decode("".join(parts), validate=True))
    require(len(raw) == m["size"], "Incomplete input")
    data = json.loads(raw)
    require(key(data) == m["digest"], "Wrong content")
    items = data["notes"] if m in (LAUNCH, EXTENSION, CONTRAST, DEPTH, DISCLOSURES, RESEARCH, EVIDENCE, FOUNDATIONS, PUBLIC_WORK) else data
    require(len(items) == m["count"], "Wrong count")
    db.append_batch(items)
    if m in (LAUNCH, EXTENSION, CONTRAST, DEPTH, DISCLOSURES, RESEARCH, EVIDENCE, FOUNDATIONS, PUBLIC_WORK):
        from foundation.search import apply_context
        apply_context(db, data["context"])
    if m in (DEPTH, DISCLOSURES):
        for ident, additions in data["annotations"].items():
            old = db.get("context", ident)
            require(old and not old.keys() & additions.keys(), "Cannot replace prior context")
            allowed = {"ties", "disclosure"} if m is DISCLOSURES else {"journal_locations", "notice_scope", "overlap"}
            require(additions.keys() <= allowed, "Unknown annotation")
            db.put("context", ident, {**old, **additions})
    result = dict(edition=db.head()["edition"], added=len(items))
    require(result["edition"] == m["after"], "Unexpected library edition")
    db.put("release", m["digest"], result)
    for tag in m["parts"]:
        db.drop("library_part", tag)
    return JSONResponse(result)
