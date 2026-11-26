from django.core.management import call_command
from django.core.management.base import BaseCommand

from factory.benchmark import run_benchmark
from factory.seed import load_master_data


class Command(BaseCommand):
    help = "Reset the database, load the master data and run benchmark steps 1-8, then print the checks"

    def add_arguments(self, parser):
        parser.add_argument("--keep", action="store_true",
                            help="Do not wipe the database first (it will fail if the benchmark was already run)")

    def handle(self, *args, **opts):
        if not opts["keep"]:
            call_command("flush", interactive=False, verbosity=0)
        seed = load_master_data()
        checks, info = run_benchmark(seed)
        bad = 0
        for desc, expected, actual, ok in checks:
            mark = "PASS" if ok else "FAIL"
            bad += not ok
            self.stdout.write(f"[{mark}] {desc:50s} expected {expected!s:>10}  got {actual!s:>10}")
        run = info["run"]
        self.stdout.write("")
        self.stdout.write(f"Run {run.ref}: material {run.material_cost} + overhead {run.overhead_cost} "
                          f"= {run.total_cost}; cost/packet {run.cost_per_packet}; "
                          f"margin {run.margin} ({run.margin_pct}%)")
        self.stdout.write(self.style.SUCCESS("All checks passed") if not bad
                          else self.style.ERROR(f"{bad} checks failed"))
