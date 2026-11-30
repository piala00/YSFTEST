"""SQL Server CI runner: per-test timing and periodic stack diagnostics.

The duration log is flushed immediately so a global timeout still leaves the
name and elapsed time of the last unfinished test in GitHub Actions logs.
"""
import hashlib
import atexit
from contextlib import contextmanager
from functools import wraps
import faulthandler
import os
import subprocess
from pathlib import Path
import runpy
import signal
import sys
import time
import unittest
from threading import Lock, local


_ACTIVE_TEST = None
_DATABASE_METRICS_REPORTER = None
TEST_PROFILE_SQL_SIMULATION = (
    "apps.transport.tests.SimulationLongueTransactionTests."
    "test_jusqu_a_une_date_le_dernier_mois_s_arrete_a_ce_jour"
)


@contextmanager
def profil_sql_simulation_pour_test(test_name):
    """Active le profil SQL exhaustif uniquement pendant le test long ciblé."""
    variable = "SIMULATION_SQL_DIAGNOSTIC"
    presente = variable in os.environ
    precedente = os.environ.get(variable)
    if test_name == TEST_PROFILE_SQL_SIMULATION:
        os.environ[variable] = "1"
    else:
        os.environ.pop(variable, None)
    try:
        yield
    finally:
        if presente:
            os.environ[variable] = precedente
        else:
            os.environ.pop(variable, None)


def instrument_tests():
    original_run = unittest.TestCase.run
    threshold = float(os.environ.get("SQL_TEST_SLOW_SECONDS", "15"))
    durations = []
    body_durations = {}
    active = {"name": None, "started": None}
    resources = {}
    resource_lock = Lock()
    atomic_local = local()
    traceback_seconds = max(0.0, float(os.environ.get("SQL_TEST_TRACEBACK_SECONDS", "180")))

    def arm_traceback_dump():
        if traceback_seconds:
            faulthandler.cancel_dump_traceback_later()
            faulthandler.dump_traceback_later(
                traceback_seconds, repeat=False, file=sys.stderr
            )

    def cancel_traceback_dump():
        faulthandler.cancel_dump_traceback_later()

    def _resource_record(name, kind, elapsed, alias=None, exceptional=False, rollback=False):
        """Agrège les ouvertures/fermetures réelles et les blocs atomic, par test ou fixture."""
        with resource_lock:
            data = resources.setdefault(name, {
                "connects": 0, "connect_seconds": 0.0, "connect_max": 0.0,
                "closes": 0, "close_seconds": 0.0, "close_max": 0.0,
                "atomic_blocks": 0, "atomic_seconds": 0.0, "atomic_max": 0.0,
                "atomic_exceptions": 0, "atomic_rollbacks": 0, "aliases": set(),
            })
            if kind == "connect":
                data["connects"] += 1
                data["connect_seconds"] += elapsed
                data["connect_max"] = max(data["connect_max"], elapsed)
            elif kind == "close":
                data["closes"] += 1
                data["close_seconds"] += elapsed
                data["close_max"] = max(data["close_max"], elapsed)
            elif kind == "atomic":
                data["atomic_blocks"] += 1
                data["atomic_seconds"] += elapsed  # durée inclusive : les atomic imbriqués se recouvrent
                data["atomic_max"] = max(data["atomic_max"], elapsed)
                data["atomic_exceptions"] += int(exceptional)
                data["atomic_rollbacks"] += int(rollback)
            if alias:
                data["aliases"].add(alias)

    def report_resource(name):
        with resource_lock:
            data = resources.get(name)
            if not data:
                return
            data = {**data, "aliases": sorted(data["aliases"])}
        if not (data["connects"] or data["closes"] or data["atomic_blocks"]):
            return
        print(
            f"[SQL-RESOURCE] {name} "
            f"connects={data['connects']} connect={data['connect_seconds']:.3f}s max_connect={data['connect_max']:.3f}s "
            f"closes={data['closes']} close={data['close_seconds']:.3f}s max_close={data['close_max']:.3f}s "
            f"atomic={data['atomic_blocks']} atomic_inclusive={data['atomic_seconds']:.3f}s "
            f"max_atomic={data['atomic_max']:.3f}s exceptions={data['atomic_exceptions']} "
            f"rollbacks={data['atomic_rollbacks']} aliases={','.join(data['aliases']) or '-'}",
            flush=True,
        )

    def report_resources():
        with resource_lock:
            items = [(name, {**data, "aliases": sorted(data["aliases"])}) for name, data in resources.items()]
        if not items:
            return
        totals = {key: sum(data[key] for _, data in items) for key in (
            "connects", "connect_seconds", "closes", "close_seconds", "atomic_blocks",
            "atomic_seconds", "atomic_exceptions", "atomic_rollbacks")}
        print(
            f"[SQL-RESOURCE-SUMMARY] connections_opened={totals['connects']} "
            f"open_seconds={totals['connect_seconds']:.3f} connections_closed={totals['closes']} "
            f"close_seconds={totals['close_seconds']:.3f} atomic_blocks={totals['atomic_blocks']} "
            f"atomic_inclusive_seconds={totals['atomic_seconds']:.3f} "
            f"atomic_exceptions={totals['atomic_exceptions']} atomic_rollbacks={totals['atomic_rollbacks']}",
            flush=True,
        )
        for name, data in sorted(items, key=lambda item: item[1]["atomic_max"], reverse=True)[:10]:
            if data["atomic_blocks"]:
                print(
                    f"[SQL-RESOURCE-ATOMIC-TOP] max={data['atomic_max']:.3f}s "
                    f"inclusive={data['atomic_seconds']:.3f}s blocks={data['atomic_blocks']} {name}",
                    flush=True,
                )
        for name, data in sorted(items, key=lambda item: item[1]["connect_max"], reverse=True)[:10]:
            if data["connects"]:
                print(
                    f"[SQL-RESOURCE-CONNECT-TOP] max={data['connect_max']:.3f}s "
                    f"total={data['connect_seconds']:.3f}s opens={data['connects']} {name}",
                    flush=True,
                )

    def report_slowest():
        if not durations:
            return
        print(f"[SQL-TEST-SUMMARY] {len(durations)} tests timed; 20 slowest:", flush=True)
        for elapsed, test_name in sorted(durations, reverse=True)[:20]:
            print(f"[SQL-TEST-TOP] {elapsed:.3f}s {test_name}", flush=True)
        # TestCase.run includes setUp/tearDown; rank that overhead separately
        # so slow fixtures are not mistaken for slow business calculations.
        overhead = [(max(0.0, elapsed - body_durations[name]), name)
                    for elapsed, name in durations if name in body_durations]
        for elapsed, name in sorted(overhead, reverse=True)[:10]:
            print(f"[SQL-TEST-OVERHEAD-TOP] {elapsed:.3f}s {name}", flush=True)

    atexit.register(report_slowest)
    atexit.register(report_resources)

    # GNU timeout sends SIGTERM: atexit handlers do not run for this signal.
    # Preserve the original termination semantics while retaining diagnostics.
    def on_termination(signum, frame):
        if active["name"] is not None:
            elapsed = time.monotonic() - active["started"]
            print(f"[SQL-TEST-INCOMPLETE] {elapsed:.3f}s {active['name']}", flush=True)
        print(f"[SQL-TEST-TERMINATED] signal={signum}", flush=True)
        report_slowest()
        report_resources()
        if _DATABASE_METRICS_REPORTER is not None:
            try:
                _DATABASE_METRICS_REPORTER()
            except Exception as exc:  # le diagnostic ne doit pas masquer SIGTERM
                print(f"[SQL-DB-REPORT-ERROR] {exc!r}", flush=True)
        faulthandler.dump_traceback(file=sys.stderr, all_threads=True)
        signal.signal(signum, signal.SIG_DFL)
        os.kill(os.getpid(), signum)

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, on_termination)

    def timed_run(self, result=None):
        global _ACTIVE_TEST
        test_name = unittest.TestCase.id(self)
        previous_test = _ACTIVE_TEST
        _ACTIVE_TEST = test_name
        started = time.monotonic()
        active["name"], active["started"] = test_name, started
        print(f"[SQL-TEST-START] {test_name}", flush=True)
        arm_traceback_dump()
        try:
            with profil_sql_simulation_pour_test(test_name):
                return original_run(self, result)
        finally:
            cancel_traceback_dump()
            elapsed = time.monotonic() - started
            active["name"], active["started"] = None, None
            _ACTIVE_TEST = previous_test
            durations.append((elapsed, test_name))
            marker = "SLOW" if elapsed >= threshold else "END"
            print(f"[SQL-TEST-{marker}] {elapsed:.3f}s {test_name}", flush=True)
            report_resource(test_name)

    unittest.TestCase.run = timed_run

    # Mesurer séparément le corps du test : TestCase.run inclut également
    # setUp/tearDown et les transactions Django. Ce marqueur permet de
    # distinguer un calcul métier lent d'une attente de fixture SQL Server.
    original_call_test_method = unittest.TestCase._callTestMethod

    def timed_test_method(self, method):
        started = time.monotonic()
        try:
            return original_call_test_method(self, method)
        finally:
            elapsed = time.monotonic() - started
            body_durations[unittest.TestCase.id(self)] = elapsed
            print(f"[SQL-TEST-BODY] {elapsed:.3f}s {unittest.TestCase.id(self)}", flush=True)

    unittest.TestCase._callTestMethod = timed_test_method

    # Django's per-test fixture lifecycle runs inside TestCase.run. Separate
    # database flush/fixture loading from the actual test method without
    # changing transaction or connection semantics.
    import inspect
    from django.test import SimpleTestCase
    for phase in ("_pre_setup", "_post_teardown"):
        # Preserve the original descriptor: Django versions may expose these
        # hooks as instance methods or classmethods. A plain function assigned
        # over a classmethod loses binding and breaks every SQL Server test.
        descriptor = inspect.getattr_static(SimpleTestCase, phase)
        is_classmethod = isinstance(descriptor, classmethod)
        original = descriptor.__func__ if is_classmethod else descriptor

        def make_timed_fixture(phase_name, original_method, class_bound):
            def timed_fixture(receiver):
                started = time.monotonic()
                try:
                    return original_method(receiver)
                finally:
                    elapsed = time.monotonic() - started
                    if elapsed >= threshold:
                        name = (receiver.__module__ + "." + receiver.__qualname__
                                if class_bound else unittest.TestCase.id(receiver))
                        print(f"[SQL-TEST-FIXTURE-SLOW] {phase_name} {elapsed:.3f}s {name}", flush=True)
            return classmethod(timed_fixture) if class_bound else timed_fixture

        setattr(SimpleTestCase, phase, make_timed_fixture(phase, original, is_classmethod))


    # Les lenteurs de setUpClass/tearDownClass ne passent pas par TestCase.run.
    # Le runner Django les déclenche via unittest.TestSuite : instrumenter ces
    # points pour distinguer préparation de données, attente SQL et test métier.
    original_class_setup = unittest.TestSuite._handleClassSetUp
    original_class_teardown = unittest.TestSuite._tearDownPreviousClass

    def timed_class_setup(self, test, result):
        global _ACTIVE_TEST
        previous = getattr(result, "_previousTestClass", None)
        current = test.__class__
        if previous is current:
            return original_class_setup(self, test, result)
        fixture_name = f"setUpClass {current.__module__}.{current.__qualname__}"
        started = time.monotonic()
        prior = (active["name"], active["started"])
        prior_test = _ACTIVE_TEST
        _ACTIVE_TEST = fixture_name
        active["name"], active["started"] = fixture_name, started
        print(f"[SQL-FIXTURE-START] {fixture_name}", flush=True)
        arm_traceback_dump()
        try:
            return original_class_setup(self, test, result)
        finally:
            cancel_traceback_dump()
            active["name"], active["started"] = prior
            _ACTIVE_TEST = prior_test
            print(f"[SQL-FIXTURE-END] {fixture_name} {time.monotonic() - started:.3f}s", flush=True)
            report_resource(fixture_name)

    def timed_class_teardown(self, test, result):
        global _ACTIVE_TEST
        previous = getattr(result, "_previousTestClass", None)
        current = test.__class__ if test is not None else None
        if previous is None or previous is current:
            return original_class_teardown(self, test, result)
        started = time.monotonic()
        name = f"{previous.__module__}.{previous.__qualname__}"
        prior = (active["name"], active["started"])
        prior_test = _ACTIVE_TEST
        _ACTIVE_TEST = f"tearDownClass {name}"
        active["name"], active["started"] = f"tearDownClass {name}", started
        print(f"[SQL-FIXTURE-START] tearDownClass {name}", flush=True)
        arm_traceback_dump()
        try:
            return original_class_teardown(self, test, result)
        finally:
            cancel_traceback_dump()
            active["name"], active["started"] = prior
            _ACTIVE_TEST = prior_test
            print(f"[SQL-FIXTURE-END] tearDownClass {name} "
                  f"{time.monotonic() - started:.3f}s", flush=True)
            report_resource(f"tearDownClass {name}")

    unittest.TestSuite._handleClassSetUp = timed_class_setup
    unittest.TestSuite._tearDownPreviousClass = timed_class_teardown

    # Mesurer les connexions réellement ouvertes/fermées et les blocs transaction.atomic.
    # Les compteurs restent passifs : aucune politique de connexion ou de transaction ne change.
    from django.db.backends.base.base import BaseDatabaseWrapper
    from django.db.transaction import Atomic

    original_connect = BaseDatabaseWrapper.connect
    original_close = BaseDatabaseWrapper.close
    original_atomic_enter = Atomic.__enter__
    original_atomic_exit = Atomic.__exit__

    def timed_connect(self):
        deja_ouverte = self.connection is not None
        started = time.monotonic()
        try:
            return original_connect(self)
        finally:
            elapsed = time.monotonic() - started
            if not deja_ouverte and self.connection is not None:
                nom = active["name"] or "[runner]"
                alias = f"{self.alias}/{self.vendor}"
                _resource_record(nom, "connect", elapsed, alias=alias)
                if elapsed >= threshold:
                    print(f"[SQL-CONNECTION-SLOW] open {elapsed:.3f}s {alias} {nom}", flush=True)

    def timed_close(self):
        etait_ouverte = self.connection is not None
        started = time.monotonic()
        try:
            return original_close(self)
        finally:
            elapsed = time.monotonic() - started
            if etait_ouverte and self.connection is None:
                nom = active["name"] or "[runner]"
                alias = f"{self.alias}/{self.vendor}"
                _resource_record(nom, "close", elapsed, alias=alias)
                if elapsed >= threshold:
                    print(f"[SQL-CONNECTION-SLOW] close {elapsed:.3f}s {alias} {nom}", flush=True)

    def timed_atomic_enter(self):
        started = time.monotonic()
        nom = active["name"] or "[runner]"
        resultat = original_atomic_enter(self)
        piles = getattr(atomic_local, "piles", None)
        if piles is None:
            piles = {}
            atomic_local.piles = piles
        piles.setdefault(id(self), []).append((started, nom))
        return resultat

    def timed_atomic_exit(self, exc_type, exc_value, traceback):
        piles = getattr(atomic_local, "piles", {})
        pile = piles.get(id(self), [])
        entree = pile.pop() if pile else None
        if not pile:
            piles.pop(id(self), None)
        connexion = getattr(self, "connection", None)
        alias = f"{connexion.alias}/{connexion.vendor}" if connexion is not None else None
        # Atomic.__exit__ annule aussi lorsque exc_type est défini, même si
        # needs_rollback n'a pas encore été positionné. Ne pas sous-compter ces retours.
        rollback = bool(exc_type is not None or (
            connexion is not None and getattr(connexion, "needs_rollback", False)
        ))
        try:
            return original_atomic_exit(self, exc_type, exc_value, traceback)
        finally:
            if entree is not None:
                started, nom = entree
                elapsed = time.monotonic() - started
                _resource_record(
                    nom, "atomic", elapsed, alias=alias,
                    exceptional=exc_type is not None, rollback=rollback,
                )
                if elapsed >= threshold:
                    print(
                        f"[SQL-TRANSACTION-SLOW] atomic {elapsed:.3f}s "
                        f"exception={exc_type is not None} rollback={rollback} {alias or '-'} {nom}",
                        flush=True,
                    )

    BaseDatabaseWrapper.connect = timed_connect
    BaseDatabaseWrapper.close = timed_close
    Atomic.__enter__ = timed_atomic_enter
    Atomic.__exit__ = timed_atomic_exit


def instrument_database_lifecycle():
    """Expose the expensive Django database phases separately from test bodies."""
    from django.test.runner import DiscoverRunner

    for phase in ("setup_databases", "teardown_databases", "run_suite"):
        original = getattr(DiscoverRunner, phase)

        def timed(self, *args, _phase=phase, _original=original, **kwargs):
            started = time.monotonic()
            print(f"[SQL-PHASE-START] {_phase}", flush=True)
            try:
                return _original(self, *args, **kwargs)
            finally:
                print(
                    f"[SQL-PHASE-END] {_phase} {time.monotonic() - started:.3f}s",
                    flush=True,
                )

        setattr(DiscoverRunner, phase, timed)



def _alias_pour_base(receiver):
    """Résout l'alias Django, y compris Atomic(using=None), DatabaseCreation et CursorWrapper."""
    alias = getattr(receiver, "alias", None)
    if alias is None:
        alias = getattr(receiver, "using", None)
    if alias is None:
        connexion = getattr(receiver, "db", None)
        if connexion is None:
            connexion = getattr(receiver, "connection", None)
        alias = getattr(connexion, "alias", None)
    return alias or "default"


def _enregistrer_mesure(metrics, operation, elapsed, failed=False, nested=False, exceptional=False):
    """Agrège une durée en séparant les erreurs réelles du contexte d'exception attendu."""
    metric = metrics.setdefault(operation, {
        "count": 0, "total": 0.0, "max": 0.0,
        "errors": 0, "exceptions": 0, "nested": 0,
    })
    metric["count"] += 1
    metric["total"] += elapsed
    metric["max"] = max(metric["max"], elapsed)
    metric["errors"] += int(failed)
    metric["exceptions"] += int(exceptional)
    metric["nested"] += int(nested)


def _enregistrer_mesure_par_test(par_alias, par_test, alias, test_name, operation,
                                  elapsed, failed=False, nested=False, exceptional=False):
    """Conserve l'alias global et attribue la mesure au contexte qui l'a réellement ouverte."""
    _enregistrer_mesure(
        par_alias.setdefault(alias, {}), operation, elapsed,
        failed=failed, nested=nested, exceptional=exceptional,
    )
    if test_name:
        _enregistrer_mesure(
            par_test.setdefault((test_name, alias), {}), operation, elapsed,
            failed=failed, nested=nested, exceptional=exceptional,
        )


def _enregistrer_atomic_scope(enregistrer, receiver, transaction, elapsed,
                              failed=False, exceptional=False):
    """Attribue l'atomic à son propriétaire ; une transaction TestCase couvre toute la classe."""
    proprietaire = transaction["test_name"]
    if proprietaire.startswith("setUpClass "):
        # Django ouvre ici la transaction de classe de TestCase. Elle reste
        # active pendant les tests et se ferme dans tearDownClass : ce n'est
        # pas une durée de setUpClass.
        proprietaire = "transaction_classe " + proprietaire[len("setUpClass "):]
    enregistrer(
        receiver, "atomic_scope", elapsed, failed=failed,
        nested=transaction["nested"],
        test_name_override=proprietaire,
        exceptional=exceptional,
    )


def _emballer_methode(original, operation, enregistrer):
    """Chronomètre une méthode en conservant strictement retour et exceptions."""
    @wraps(original)
    def timed(self, *args, **kwargs):
        started = time.monotonic()
        failed = False
        try:
            return original(self, *args, **kwargs)
        except BaseException:
            failed = True
            raise
        finally:
            enregistrer(self, operation, time.monotonic() - started, failed)
    return timed


def instrument_database_activity():
    """Mesure requêtes SQL, connexions, transactions et cycle de vie des bases."""
    global _DATABASE_METRICS_REPORTER

    if _DATABASE_METRICS_REPORTER is not None:
        return _DATABASE_METRICS_REPORTER

    from django.db.backends.base.base import BaseDatabaseWrapper
    from django.db.backends.base.creation import BaseDatabaseCreation
    from django.db.backends.utils import CursorWrapper
    from django.db.transaction import Atomic

    par_alias = {}
    par_test = {}
    pile = local()
    etat = {"reported": False}
    slow_seconds = max(0.0, float(os.environ.get("SQL_DB_SLOW_SECONDS", "5")))

    def enregistrer(receiver, operation, elapsed, failed=False, nested=False,
                    test_name_override=None, exceptional=False):
        alias = _alias_pour_base(receiver)
        test_name = _ACTIVE_TEST if test_name_override is None else test_name_override
        _enregistrer_mesure_par_test(
            par_alias, par_test, alias, test_name, operation, elapsed,
            failed=failed, nested=nested, exceptional=exceptional,
        )
        # Une exception SQL peut être attendue et interceptée par un test.
        # L'identifier sans SQL ni paramètres permet de retrouver son propriétaire.
        if failed:
            print(
                f"[SQL-DB-EXCEPTION] operation={operation} alias={alias} "
                f"elapsed={elapsed:.3f}s test={test_name or '[runner]'} "
                f"exception_context={int(exceptional)}",
                flush=True,
            )
        if elapsed >= slow_seconds:
            print(
                f"[SQL-DB-SLOW] operation={operation} alias={alias} "
                f"elapsed={elapsed:.3f}s error={int(failed)} "
                f"exception_context={int(exceptional)} "
                f"test={test_name or '[runner]'}",
                flush=True,
            )

    # Les marqueurs [SQL-RESOURCE] historiques restent disponibles.
    # Ce registre ajoute un agrégat commun par alias/test pour connexions et transactions.
    for operation in (
        "ensure_connection", "connect", "close", "commit", "rollback",
        "set_autocommit", "savepoint", "savepoint_commit", "savepoint_rollback",
    ):
        original = getattr(BaseDatabaseWrapper, operation, None)
        if original is not None:
            setattr(
                BaseDatabaseWrapper, operation,
                _emballer_methode(original, operation, enregistrer),
            )

    # Chronométrer les appels de curseur sans conserver SQL ni paramètres.
    for operation in ("execute", "executemany", "callproc"):
        original = getattr(CursorWrapper, operation, None)
        if original is not None:
            setattr(
                CursorWrapper, operation,
                _emballer_methode(original, f"cursor_{operation}", enregistrer),
            )

    # Le cycle public inclut migrations et fermeture ; les méthodes internes
    # héritées séparent aussi la phase DDL quand le backend appelle super().
    for operation in (
        "create_test_db", "_create_test_db", "destroy_test_db", "_destroy_test_db",
        "clone_test_db", "_clone_test_db", "serialize_db_to_string",
        "deserialize_db_from_string",
    ):
        original = getattr(BaseDatabaseCreation, operation, None)
        if original is not None:
            setattr(
                BaseDatabaseCreation, operation,
                _emballer_methode(original, operation, enregistrer),
            )

    original_enter = Atomic.__enter__
    original_exit = Atomic.__exit__

    def timed_atomic_enter(self):
        started = time.monotonic()
        test_name = _ACTIVE_TEST or "[runner]"
        failed = False
        try:
            result = original_enter(self)
        except BaseException:
            failed = True
            raise
        finally:
            enregistrer(
                self, "atomic_enter", time.monotonic() - started,
                failed, test_name_override=test_name,
            )
        transactions = getattr(pile, "transactions", [])
        alias = _alias_pour_base(self)
        nested = any(item["alias"] == alias for item in transactions)
        transactions.append({
            "id": id(self), "alias": alias, "started": started,
            "nested": nested, "test_name": test_name,
        })
        pile.transactions = transactions
        return result

    def timed_atomic_exit(self, exc_type, exc_value, traceback):
        started = time.monotonic()
        failed = False
        try:
            return original_exit(self, exc_type, exc_value, traceback)
        except BaseException:
            failed = True
            raise
        finally:
            enregistrer(
                self, "atomic_exit", time.monotonic() - started,
                failed, exceptional=exc_type is not None,
            )
            transactions = getattr(pile, "transactions", [])
            index = next(
                (i for i in range(len(transactions) - 1, -1, -1)
                 if transactions[i]["id"] == id(self)),
                None,
            )
            if index is not None:
                transaction = transactions.pop(index)
                _enregistrer_atomic_scope(
                    enregistrer, self, transaction,
                    time.monotonic() - transaction["started"],
                    failed=failed, exceptional=exc_type is not None,
                )
                pile.transactions = transactions

    Atomic.__enter__ = timed_atomic_enter
    Atomic.__exit__ = timed_atomic_exit

    def reporter():
        if etat["reported"]:
            return
        etat["reported"] = True
        try:
            if not par_alias:
                print("[SQL-DB-SUMMARY] aucune opération observée", flush=True)
                return
            for alias, operations in sorted(par_alias.items(), key=lambda item: str(item[0])):
                details = []
                for operation, metric in sorted(operations.items()):
                    details.append(
                        f"{operation}:n={metric['count']},total={metric['total']:.3f}s,"
                        f"max={metric['max']:.3f}s,err={metric['errors']},"
                        f"exception_context={metric['exceptions']},nested={metric['nested']}"
                    )
                print(f"[SQL-DB-SUMMARY] alias={alias} " + " ".join(details), flush=True)

            def score(item):
                # Les opérations sont imbriquées ; classer sur le plus grand total
                # d'une opération évite de les additionner artificiellement.
                return max(
                    (metric["total"] for metric in item[1].values()),
                    default=0.0,
                )

            for (test_name, alias), operations in sorted(
                par_test.items(), key=score, reverse=True
            )[:15]:
                details = " ".join(
                    f"{name}={metric['count']}/{metric['total']:.3f}s"
                    f"/max:{metric['max']:.3f}s/err:{metric['errors']}"
                    f"/exception_context:{metric['exceptions']}"
                    for name, metric in sorted(operations.items())
                )
                print(
                    f"[SQL-DB-TEST-TOP] {test_name} alias={alias} {details}",
                    flush=True,
                )
        except Exception as exc:
            import traceback
            print(f"[SQL-DB-REPORT-ERROR] {exc!r}", flush=True)
            traceback.print_exc(file=sys.stderr)

    _DATABASE_METRICS_REPORTER = reporter
    atexit.register(reporter)
    return reporter


def patch_sqlserver_drop_batch(database_creation_class=None):
    """Applique le SINGLE_USER + DROP DATABASE dans un seul batch SQL Server.

    mssql-django 2.0.0 exécute ces deux instructions par deux appels
    cursor.execute(). Microsoft recommande un batch unique pour empêcher
    une autre session de prendre la connexion SINGLE_USER entre les deux.
    Ce patch ne concerne que le runner de tests SQL Server.
    """
    if database_creation_class is None:
        if os.environ.get("DB_ENGINE", "").lower() != "mssql":
            return False
        from mssql.creation import DatabaseCreation
        database_creation_class = DatabaseCreation

    original = database_creation_class._destroy_test_db
    if getattr(original, "_erp_same_batch", False):
        return False

    @wraps(original)
    def destroy_test_db(self, test_database_name, verbosity):
        database = self.connection.ops.quote_name(test_database_name)
        with self.cursor() as cursor:
            if self.connection.to_azure_sql_db:
                # Azure SQL ne prend pas en charge SINGLE_USER.
                cursor.execute(f"DROP DATABASE {database}")
            else:
                cursor.execute(
                    f"ALTER DATABASE {database} SET SINGLE_USER WITH ROLLBACK IMMEDIATE; "
                    f"DROP DATABASE {database}"
                )

    destroy_test_db._erp_same_batch = True
    database_creation_class._destroy_test_db = destroy_test_db
    if database_creation_class.__module__ == "mssql.creation":
        print("[SQL-DB-DROP-BATCH] backend=mssql-django same_batch=1", flush=True)
    return True


def shard_for_class(key, count):
    """Affectation stable d'une classe entière, ajustée avec les durées CI observées."""
    if count < 1:
        raise ValueError("nombre de shards invalide")
    assigned = int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big") % count
    if count == 2:
        # Mesure réelle CI #1155 (29/11/2026) : shard 0 = 384 tests / 432.680s ;
        # shard 1 = 507 tests / 710.326s. Trois classes du shard 1 expliquent
        # 136.648s mesurées : BaseSQLServerTests (64.155s), DossierGenereReelTests
        # (37.488s) et ScenarioTroisDossiersTests (35.005s). Leurs fixtures de
        # classe sont à 0.000s ; les déplacer vers le shard 0 projette
        # 569.328s / 573.678s pour les deux suites principales.
        # SimulationLongueTransactionTests reste sur le shard 1 : le profil SQL
        # exhaustif est activé autour de ce test exact par timed_run, dans la
        # même base que la suite (pas de seconde création/destruction de base).
        # Les connexions ne sont pas le goulot (98 ouvertures en 0.295s sur 0,
        # 100 en 0.318s sur 1). Création des bases : 24.339s / 24.972s.
        # Le timeout principal reste 16 minutes ; aucune classe n'est divisée.
        overrides = {
            "apps.transport.tests.SimulationPlusieursMoisTests": 0,
            "apps.transport.tests.SimulationLongueTransactionTests": 1,
            "apps.core.tests_dossiers_parcours.DossierGenereReelTests": 0,
            "apps.core.tests_reprise_sage_complete.EcranRepriseTests": 0,
            "apps.core.tests_base_donnees.BaseSQLiteTests": 1,
            "apps.core.tests_base_donnees.BaseSQLServerTests": 0,
            "apps.core.tests_administration_onglets.AdministrationOngletsTests": 1,
            "apps.echanges.tests.ScenarioTroisDossiersTests": 0,
            "apps.echanges.tests_synchro.SynchronisationRelaisInternetTests": 1,
            "apps.echanges.tests_imprevus_voyage.ImprevusTroisDossiersTests": 1,
        }
        assigned = overrides.get(key, assigned)
    return assigned


def partition_suite():
    """Partition stable par classe, sans dupliquer les fixtures Django."""
    shard = int(os.environ.get("SQL_TEST_SHARD", "0"))
    count = int(os.environ.get("SQL_TEST_SHARDS", "1"))
    if count < 1 or not 0 <= shard < count:
        raise ValueError("SQL_TEST_SHARD/SQL_TEST_SHARDS invalides")
    if count == 1:
        return
    from django.test.runner import DiscoverRunner
    original_build = DiscoverRunner.build_suite

    def build_partition(self, *args, **kwargs):
        suite = original_build(self, *args, **kwargs)
        def walk(node):
            for child in node:
                if isinstance(child, unittest.TestSuite):
                    yield from walk(child)
                else:
                    yield child
        selected = []
        for test in walk(suite):
            cls = type(test)
            key = cls.__module__ + "." + cls.__qualname__
            assigned = shard_for_class(key, count)
            if assigned == shard:
                selected.append(test)
        print(f"[SQL-SHARD] {shard + 1}/{count}: {len(selected)} tests", flush=True)
        return unittest.TestSuite(selected)
    DiscoverRunner.build_suite = build_partition


def main():
    # Sans matrice explicite, exécuter la suite entière dans un seul processus.
    # Le lancement implicite de deux SQL Server sur un même runner a causé
    # SIGBUS (-7). La matrice CI définit SQL_TEST_SHARD explicitement.
    if "SQL_TEST_SHARD" not in os.environ:
        os.environ["SQL_TEST_SHARD"] = "0"
        os.environ["SQL_TEST_SHARDS"] = "1"
    repository_root = Path(__file__).resolve().parents[1]
    sys.path.insert(0, str(repository_root))
    os.chdir(repository_root)
    os.environ.setdefault("SQL_TEST_TIMINGS", "1")
    faulthandler.enable(all_threads=True)
    instrument_tests()
    instrument_database_lifecycle()
    instrument_database_activity()
    if os.environ.get("DB_ENGINE", "").lower() == "mssql":
        if not patch_sqlserver_drop_batch():
            raise RuntimeError("Le correctif de destruction SQL Server n'a pas été appliqué")
    partition_suite()
    # Preserve explicit Django test labels/options for targeted diagnosis.
    # The default invocation still runs the complete assigned CI shard.
    sys.argv = ["manage.py", "test", "--noinput", "-v2", *sys.argv[1:]]
    try:
        runpy.run_path(str(repository_root / "manage.py"), run_name="__main__")
    finally:
        faulthandler.cancel_dump_traceback_later()


if __name__ == "__main__":
    main()
