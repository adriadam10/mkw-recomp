"""The fetch ahead of a Get Mods page's sound previews (PreviewPrefetch in runtime/ui/pages/get_mods/get_mods_audio.cpp),
cut from the real source and built without SDL or a process: the thread is run by hand and gamebanana.py's runs are
recorded.

- the page's list starts one thread, which runs `audio URL...` with the list in order;
- the same list again, every frame the page is drawn, asks nothing; an empty one (a page of mods only) neither;
- a newer page's list while the thread is busy starts no second thread: the thread runs only the newest list (a page
  left before its run began is not fetched);
- once the thread is done, a new list starts it again.

Usage: uv run pytest tests/runtime/ui/pages/get_mods/test_get_mods_audio_ahead.py
"""

from __future__ import annotations

from pathlib import Path

import pytest

import srccut

ROOT = Path(__file__).resolve().parents[5]
SOURCE = ROOT / "runtime/ui/pages/get_mods/get_mods_audio.cpp"


HARNESS = r"""
#include <cstdio>
#include <functional>
#include <string>
#include <vector>

#define SDLCALL
typedef struct SDL_Thread SDL_Thread;
typedef int (*SDL_ThreadFunction)(void *);
static SDL_ThreadFunction thread_fn;
static int threads;
static SDL_Thread *SDL_CreateThread(SDL_ThreadFunction fn, const char *, void *) {
    thread_fn = fn, threads++;
    return reinterpret_cast<SDL_Thread *>(&thread_fn);
}
static void SDL_DetachThread(SDL_Thread *) {}
struct Guard {  // S.lock: one thread here
    Guard() {}
    ~Guard() {}
};
static int RunScript(const char *, const std::vector<std::string> &args, const std::function<void(const std::string &)> &) {
    printf("run");
    for (const std::string &a : args) printf(" %s", a.c_str());
    printf("\n");
    return 0;
}

#include "ahead.inc"

static void ask(std::vector<std::string> urls) {
    PreviewPrefetch("/game", urls);
    printf("threads %d running %d\n", threads, (int)A.running);
}

int main() {
    ask({"a", "b"});
    ask({"a", "b"});
    ask({});
    ask({"c"});
    ask({"d"});
    thread_fn(nullptr);
    printf("done running %d\n", (int)A.running);
    ask({"d"});
    ask({"e"});
    thread_fn(nullptr);
    return 0;
}
"""


@pytest.fixture(scope="module")
def out(tmp_path_factory: pytest.TempPathFactory) -> list[str]:
    cuts = {
        "ahead.inc": "namespace {\n"
        + srccut.between(SOURCE, "// The fetch ahead of the page's previews", "SDL_Mutex *Lock()")
        + srccut.function(SOURCE, "int SDLCALL AheadWorker(")
        + "}\n"
        + srccut.function(SOURCE, "void PreviewPrefetch(")
    }
    flags = ("-x", "c++", "-std=c++17", "-Wall", "-Werror", "-Wno-unused-function")
    exe = srccut.build(tmp_path_factory.mktemp("get_mods_audio_ahead"), HARNESS, cuts, flags=flags)
    return srccut.output(exe).splitlines()


def test_a_pages_list_starts_one_thread(out: list[str]) -> None:
    assert out[0] == "threads 1 running 1"


def test_the_same_list_or_an_empty_one_asks_nothing(out: list[str]) -> None:
    assert out[1:3] == ["threads 1 running 1", "threads 1 running 1"]


def test_a_newer_list_waits_for_the_run_and_only_the_newest_runs(out: list[str]) -> None:
    assert out[3:5] == ["threads 1 running 1", "threads 1 running 1"]
    assert out[5:7] == ["run audio d", "done running 0"]


def test_a_new_list_after_the_thread_ended_starts_it_again(out: list[str]) -> None:
    assert out[7:] == ["threads 1 running 0", "threads 2 running 1", "run audio e"]
