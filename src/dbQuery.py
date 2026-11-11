from pathlib import Path
from typing import Optional, Callable, Generator, Any
from worker import Worker
from rapidfuzz import fuzz
from parser import Pair, Parser
from random import shuffle
from lexer import Lexer
import inspect
import time
import json
from logging import getLogger

logger = getLogger(__name__)

class Song:
    def __init__(self, song_path: str, score_list: list, root: 'Query', query: list[dict]) -> None:
        self.root = root
        self.query = query
        self.path = song_path
        self.score_list = score_list
        self.score = 0

        for score in self.score_list:
            self.score += score[1]

    def get(self, key: str):
        return self.root.data[self.path][key]

    def __eq__(self, value: object, /) -> bool:
        if isinstance(value, Song):
            return self.path == value.path
        else:
            return NotImplemented


class Playable:
    def __init__(self, playable: list, playable_type: str) -> None:
        self.playable_type: str = playable_type
        self.playable: list = playable
        self.type: str = "playlist" if len(playable) > 0 and isinstance(playable[0], Playlist) else "song"
        self.sort()

    def sort(self):
        if self.type == "playlist":
            self.playable.sort(key=lambda x: (x.score, len(x.songs)), reverse=True)
        else:
            self.playable.sort(key=lambda x: x.score, reverse=True)

    def get_playable(self, index: int):
        if self.type == "playlist":
            return [i.path for i in self.playable[index]]
        if self.type == "song":
            return [self.playable[index].path]

    def get_playable_type(self):
        return self.playable_type

    def __iter__(self):
        for i in self.playable:
            yield i

    def __eq__(self, value: object, /) -> bool:
        if isinstance(value, Playable):
            if value.playable_type == self.playable_type:
                return self.playable == value.playable
            else:
                return False
        else:
            return NotImplemented

class Playlist:
    def __init__(self, songs: list[Song], playlist_name: str, root_song: Optional[Song]) -> None:
        self.name = playlist_name
        self.root_song = root_song
        self.songs: list[Song] = songs
        self.artist = self._get_artist()
        self._sort_song()
        self.score = self._get_score()

    def _sort_song(self):
        if self.name != "":
            self.songs.sort(key=lambda x: x.get("playlists")[self.name] if x.get("playlists").get(self.name) is not None else float("inf"))

    def _get_score(self):
        score = 0
        for song in self.songs:
            score += song.score
        return score / max(len(self.songs), 1)

    def _get_artist(self):
        unformated = {}
        results = {}
        first_seen_order = {}
        order_counter = 0
        for song in self.songs:
            artists = set()
            for a in song.get("artist"):
                none_formated = a
                a = a.strip().lower()
                if a not in artists:
                    artists.add(a)
                    if a not in first_seen_order:
                        first_seen_order[a] = order_counter
                        order_counter += 1
                    unformated[a] = none_formated
                    results[a] = results.get(a, 0) + 1
        most_appearances = max(results.values(), default=0)
        top_artists = [a for a, c in results.items() if c == most_appearances]
        top_artists.sort(key=lambda a: first_seen_order[a])
        if top_artists:
            return unformated[top_artists[0]]
        return ""
    def __iter__(self):
        for i in self.songs:
            yield i

    def __eq__(self, value: object, /) -> bool:
        if isinstance(value, Playlist):
            return value.songs == self.songs
        else:
            return NotImplemented

class Query:
    def __init__(self, db_path) -> None:
        self.db_path: Path = db_path if isinstance(db_path, Path) else Path(db_path)
        self.data = self._load_file()
        self.funcs = {
                "fuzz": self._fuzz,
                "re": self._glob,
                "eq": self._eq,
                }
        self.op_funcs = {
                "and": self._and,
                "or": self._or,
                None: self._or,
                }
        self._fuzz_cache = {}
        self._playlist_cache = {}
        self._query_worker = Worker(self._query)

        self.options = {
                "songs": {
                    "funcs": [],
                    "key_word": "songs",
                    },
                "loop": {
                    "funcs": [],
                    "key_word": "loop",
                    },
                "append": {
                    "funcs": [],
                    "key_word": "append",
                    },
                "insert-next": {
                    "funcs": [],
                    "key_word": "insert-next",
                    },
                "append-playlist": {
                    "funcs": [self.get_playlists],
                    "key_word": "append",
                    },
                "all-matches": {
                    "funcs": [lambda x : [Playlist(x, "", None)], self.shuffle_playlists],
                    "key_word": "playlists",
                    },
                "shuffled-playlists": {
                    "funcs": [self.get_playlists, self.shuffle_playlists],
                    "key_word": "playlists",
                    },
                "default": {
                    "funcs": [self.get_playlists],
                    "key_word": "playlists",
                    },
                }

    def _load_file(self):
        if not self.db_path.is_file():
            raise FileNotFoundError(f"File {self.db_path} dose not exst.")
        with open(self.db_path, "r") as f:
            data = json.load(f)
        return data["music"]

    def _and(self, b1: bool, b2: bool):
        return b1 and b2

    def _or(self, b1: bool, b2: bool):
        return b1 or b2

    def _eq(self, v1: str, v2: str):
        return float(v1 == v2)

    def _fuzz(self, value: str, query: str):
        cached =  self._fuzz_cache.get((value, query))
        if cached is not None: # this has to check against None since a cached value of 0 is falsy
            return cached
        min_score = 60
        p_weight = 0.60
        s_weight = 1 - p_weight
        p_ratio = fuzz.partial_token_set_ratio(value, query)
        min_p_ratio = (min_score - (100 * s_weight)) / p_weight
        if p_ratio < min_p_ratio:
            self._fuzz_cache[(value, query)] = 0
            return 0
        s_ratio = fuzz.token_set_ratio(value, query)
        score = ((p_ratio * p_weight) + (s_ratio * s_weight))
        result = max((score - min_score) / (100 - min_score), 0)
        self._fuzz_cache[(value, query)] = result
        return result

    def _glob(self, string: str, pattern: str):
        pattern_idx, string_idx = 0, 0
        pattern_star_idx = -1
        string_backtrack_idx = -1

        p_len = len(pattern)
        s_len = len(string)
        while string_idx < s_len:
            if pattern_idx < p_len and (pattern[pattern_idx] == string[string_idx] or pattern[pattern_idx] == '?'):
                pattern_idx += 1
                string_idx += 1
                
            elif pattern_idx < p_len and pattern[pattern_idx] == '*':
                pattern_star_idx = pattern_idx
                string_backtrack_idx = string_idx
                pattern_idx += 1 

            elif pattern_star_idx != -1:
                pattern_idx = pattern_star_idx + 1
                string_backtrack_idx += 1
                string_idx = string_backtrack_idx

            else:
                return 0
        while pattern_idx < p_len and pattern[pattern_idx] == '*':
            pattern_idx += 1

        return float(pattern_idx == p_len)

    def _score_song(self, song: str, querys: list[dict]):
        result = False
        score = []
        song_data = self.data[song]
        for query in querys:
            if query["op"] == "and" and not result:
                return (False, [])
            elif query["op"] == "or" and result:
                continue
            elif query["func"] == "self":
                query_result, s = self._score_song(song, query["value"])
                score = s + score
            elif query["func"] in self.funcs:
                value = song_data.get(query["key"])
                if value is None:
                    return (False, [])
                if isinstance(value, (dict, list)):
                    query_result = 0.0
                    for val in value:
                        tmp = self.funcs[query["func"]](val.lower().strip(), query["value"].lower().strip())
                        if tmp > query_result:
                            query_result = tmp
                else:
                    query_result = self.funcs[query["func"]](value.lower().strip(), query["value"].lower().strip())
                if query_result > 0:
                    score.append([query["key"], query_result])
            else:
                print("function not found")
                continue
            result = self.op_funcs[query["op"]](result, query_result > 0)
        return (result, score)

    def _query_db(self, querys):
        results = []
        total = 0
        for song in self.data:
            if total % 100 == 0:
                yield 
            result = self._score_song(song, querys)
            if result[0]:
                results.append(Song(song, result[1], self, querys))
            total += 1
        return results

    def _compile_ast(self, ast: Pair, i_op = None):
        if ast.data_type != "scope":
            return [{"func": ast.data_type, "key": ast.key, "value": ast.data, "op": i_op}]
        op = None
        results = []
        for pair in ast.data:
            if pair.data_type == "operator":
                op = pair.data
            else:
                results += self._compile_ast(pair, op)
        return [{"func": "self", "key": ast.key.strip().lower() if isinstance(ast.key, str) else ast.key, "value": results.strip().lower() if isinstance(results, str) else results, "op": i_op}]

    def _query_playlists(self, playlists_names):
        total_iters = 0
        for song in self.data:
            if total_iters % 100 == 0:
                yield
            for playlist in self.data[song].get("playlists", []):
                if playlist in playlists_names:
                    playlists_names[playlist]["songs"].append(Song(song, self._score_song(song, playlists_names[playlist]["root_song"].query)[1], self, playlists_names[playlist]["root_song"].query))
            total_iters += 1
        return playlists_names

    def get_playlists(self, songs: list[Song]):
        playlists_names = {}
        for root_song in songs:
            if len(root_song.get("playlists")) == 0:
                playlists_names[root_song.get("title")] = {"songs": [], "root_song": root_song}
                playlists_names[root_song.get("title")]["songs"] = [root_song]
            for playlist in root_song.get("playlists"):
                playlists_names[playlist] = {"songs": [], "root_song": root_song}
        yield from self._query_playlists(playlists_names)
        results = []
        for playlist in playlists_names:
            if len(playlists_names[playlist]["songs"]) > 0:
                results.append(Playlist(playlists_names[playlist]["songs"], playlist, playlists_names[playlist]["root_song"]))
        return results

    def shuffle_playlists(self, playlists: list[Playlist]):
        for playlist in playlists:
            shuffle(playlist.songs)
            yield
        return playlists

    def _query(self, ast: Pair):
        asm = self._compile_ast(ast)
        results = yield from self._query_db(asm)
        options = self.options.get(asm[0]["key"], self.options["default"]) 
        for worker in options["funcs"]:
            obj = worker(results)
            if isinstance(obj, Generator):
                results = yield from obj
            else:
                results = obj
        return Playable(results, options["key_word"])

    def query(self, ast: Pair, work_time: float, restart: bool = False):
        return self._query_worker.do_work(work_time, restart, ast)

if __name__ == "__main__":
    def print_playable(results):
        for i in results:
            if results.type == "playlist":
                print(f"{i.name:<150}{i.score}")
            else:
                print(f"{i.get('title'):<150}{i.score}")
    lexer  = Lexer()
    parser = Parser()
    query = Query("data/db.json")
    string = "add: artist: ironmouse and title: left right"
    tokens = lexer.lex(string)
    ast = parser.parse(tokens)
    start = time.time()
    running = True
    loops = 0
    while running:
        results = query.query(ast, 0.01) 
        # print(f"iter: {loops}")
        if results is not None:
            running = False
        loops += 1;
    print(f"Total loops took {loops}")
    print(f"Took {time.time() - start} secounds to run")
    print(f"Total data {len(query.data)}")
    print(f"query string '{string}'")
    print_playable(results)

