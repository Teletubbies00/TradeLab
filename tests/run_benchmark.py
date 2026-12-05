import io
import json
import re
import sys
import time
from pathlib import Path
from contextlib import redirect_stdout

from app.agent import run_agent


BASE_DIR = Path(__file__).resolve().parent
CASE_FILE = BASE_DIR / "benchmark_cases.json"
RESULT_DIR = BASE_DIR / "results"


def run_benchmark(version):
    cases = json.loads(
        CASE_FILE.read_text(encoding="utf-8-sig")
    )

    RESULT_DIR.mkdir(parents=True, exist_ok=True)
    output_file = RESULT_DIR / f"{version}.json"

    if output_file.exists():
        raise FileExistsError(
            f"Result already exists: {output_file}"
        )

    results = []

    for index, case in enumerate(cases, start=1):
        print(
            f"[{index}/{len(cases)}] "
            f"{case['id']}: {case['question']}",
            flush=True
        )

        buffer = io.StringIO()
        start = time.perf_counter()
        answer = None
        error = None

        try:
            with redirect_stdout(buffer):
                answer = run_agent(case["question"])

        except Exception as exc:
            error = f"{type(exc).__name__}: {exc}"

        elapsed = time.perf_counter() - start
        trace = buffer.getvalue()

        tool_calls = re.findall(
            r"\[Tool Call\]\s+([^\s]+)", trace
        )

        llm_calls = len(
            re.findall(r"\[Agent Step \d+\]", trace)
        )

        result = {
            **case,
            "version": version,
            "answer": answer,
            "tool_calls": tool_calls,
            "llm_calls": llm_calls,
            "elapsed_seconds": round(elapsed, 3),
            "error": error,
            "trace": trace
        }

        results.append(result)

        output_file.write_text(
            json.dumps(
                results,
                ensure_ascii=False,
                indent=2
            ),
            encoding="utf-8"
        )

        print(trace)
        print(f"Elapsed: {elapsed:.3f}s")

        if error:
            print(f"Error: {error}")

        print("-" * 60, flush=True)

    print(f"Results saved to: {output_file}")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(
            "Usage: python -m tests.run_benchmark <version>"
        )

    run_benchmark(sys.argv[1])
