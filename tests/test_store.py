"""The store under threads: questions are assessed several at a time, and each one reads and writes."""

from concurrent.futures import ThreadPoolExecutor


def test_many_threads_may_read_and_write_one_store(store):
    def work(thread: int) -> None:
        for number in range(200):
            key = f"{thread}-{number}"
            if store.chance(key) is None:
                store.keep_chance(key, 0.5)
            assert store.chance(key) == 0.5 and store.tags(key) is None

    with ThreadPoolExecutor(8) as pool:
        list(pool.map(work, range(16)))  # raises here if any thread failed
