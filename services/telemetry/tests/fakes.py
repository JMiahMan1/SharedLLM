"""In-memory Redis double for telemetry service tests (no fakeredis dependency)."""


class FakeRedis:
    def __init__(self):
        self.strings: dict[str, str] = {}
        self.sets: dict[str, set] = {}
        self.zsets: dict[str, dict] = {}
        self.lists: dict[str, list] = {}
        self.hashes: dict[str, dict[str, str]] = {}

    async def get(self, key):
        return self.strings.get(key)

    async def set(self, key, value, ex=None, nx=False):
        if nx and key in self.strings:
            return None
        self.strings[key] = value
        return True

    async def delete(self, key):
        self.strings.pop(key, None)
        self.sets.pop(key, None)
        self.zsets.pop(key, None)
        self.lists.pop(key, None)
        self.hashes.pop(key, None)
        return 1

    async def expire(self, key, seconds):
        """Expiry is not modelled; the key stays."""
        return any(key in store for store in (self.strings, self.sets, self.zsets, self.lists, self.hashes))

    async def sadd(self, key, *members):
        bucket = self.sets.setdefault(key, set())
        before = len(bucket)
        bucket.update(members)
        return len(bucket) - before

    async def sismember(self, key, member):
        return member in self.sets.get(key, set())

    async def srem(self, key, *members):
        bucket = self.sets.get(key, set())
        before = len(bucket)
        bucket.difference_update(members)
        return before - len(bucket)

    async def smembers(self, key):
        return self.sets.get(key, set())

    async def zadd(self, key, mapping):
        for member, score in mapping.items():
            if not isinstance(score, (int, float)):
                raise ValueError(f"score for {member!r} is not a number: {score!r}")
        self.zsets.setdefault(key, {}).update(mapping)
        return len(mapping)

    async def zrem(self, key, member):
        return 1 if self.zsets.get(key, {}).pop(member, None) is not None else 0

    async def zrangebyscore(self, key, min_, max_, start=0, num=None):
        lo = float("-inf") if min_ == "-inf" else float(min_)
        hi = float("inf") if max_ == "+inf" else float(max_)
        items = sorted(
            ((score, member) for member, score in self.zsets.get(key, {}).items() if lo <= score <= hi),
            key=lambda x: x[0],
        )
        sliced = items[start:] if num is None else items[start : start + num]
        return [m for _, m in sliced]

    async def zremrangebyscore(self, key, min_, max_):
        """Remove all members with score between min_ and max_ inclusive."""
        bucket = self.zsets.get(key, {})
        removed = [m for m, s in bucket.items() if min_ <= s <= max_]
        for m in removed:
            del bucket[m]
        return len(removed)

    async def zrevrange(self, key, start, end):
        items = sorted(self.zsets.get(key, {}).items(), key=lambda x: x[1], reverse=True)
        ids = [m for m, _ in items]
        return ids[start:] if end == -1 else ids[start:end + 1]

    async def rpush(self, key, value):
        self.lists.setdefault(key, []).append(value)
        return len(self.lists[key])

    async def ltrim(self, key, start, end):
        items = self.lists.get(key, [])
        self.lists[key] = items[start:] if end == -1 else items[start:end + 1]

    async def lrange(self, key, start, end):
        items = self.lists.get(key, [])
        return items[start:] if end == -1 else items[start:end + 1]

    async def lrem(self, key, count, value):
        items = self.lists.get(key, [])
        removed = 0
        while value in items and (count == 0 or removed < count):
            items.remove(value)
            removed += 1
        return removed

    async def lset(self, key, index, value):
        self.lists.setdefault(key, [])[index] = value
        return True

    async def hget(self, key, field):
        return self.hashes.get(key, {}).get(field)

    async def hset(self, key, field, value):
        self.hashes.setdefault(key, {})[field] = value
        return 1

    async def hgetall(self, key):
        return dict(self.hashes.get(key, {}))

    async def hkeys(self, key):
        return list(self.hashes.get(key, {}).keys())

    async def hlen(self, key):
        return len(self.hashes.get(key, {}))

    async def hdel(self, key, field):
        bucket = self.hashes.get(key, {})
        return 1 if bucket.pop(field, None) is not None else 0

    async def scan_iter(self, match="*", count=100):
        prefix = match.rstrip("*")
        for key in [*self.strings, *self.hashes, *self.lists, *self.sets, *self.zsets]:
            if key.startswith(prefix):
                yield key

    async def aclose(self):
        return None
