import inspect
import json
import os
import time
import uuid
from collections.abc import Iterator, Mapping, Sequence
from typing import Any, Literal, overload

import boto3
import psycopg
import pytest
from arkitekt_datalayer.models import BigFileStore, ZarrStore
from asgiref.sync import async_to_sync, sync_to_async
from authentikate import settings as authentikate_settings
from authentikate.models import Client, Membership, Organization, User
from botocore.client import BaseClient
from botocore.config import Config
from django.contrib.contenttypes.management import create_contenttypes
from django.db.models.signals import post_migrate
from dokker import PortNotFoundError, testing
from dokker.deployment import Deployment
from kante.context import HttpContext, UniversalRequest
from moto import mock_aws
from numpy.typing import NDArray
from pytest_django import DjangoDbBlocker
from pytest_django.fixtures import SettingsWrapper
from strawberry.http.temporal_response import TemporalResponse
from strawberry.types import ExecutionResult

from core.models import ArrayDataset, Folder, NeuronModel
from tests.fixture_types import (
    AExecute,
    BackendStack,
    BigFileStoreFactory,
    CreateArrayDatasetFactory,
    DatasetFactory,
    Grant,
    GraphQLData,
    GuestFactory,
    NeuronModelFactory,
    SimulationChain,
    SimulationChainFactory,
    ZarrReader,
    ZarrStoreFactory,
    ZarrUploader,
)


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem: pytest.Function) -> bool | None:
    """Run an async test as Django's TestCase does: on its own loop, called from this thread.

    Its ORM calls then come back to this thread's connection, inside the test's transaction,
    so a plain ``django_db`` test sees its rows and rolls them back; no ``transaction=True``.
    """
    if not inspect.iscoroutinefunction(pyfuncitem.obj):
        return None
    names = pyfuncitem._fixtureinfo.argnames
    async_to_sync(pyfuncitem.obj)(**{name: pyfuncitem.funcargs[name] for name in names})
    return True


@pytest.fixture(scope="session", autouse=True)
def flush_only_filled_tables() -> Iterator[None]:
    """A ``transaction=True`` teardown deletes the rows of the tables a test filled.

    Django truncates every table instead, recreating each table's and index's files per test.
    Its foreign keys are deferred, so the deletes may run in any order in the flush's transaction.
    """
    from django.db.backends.postgresql.operations import DatabaseOperations

    def sql_flush(
        self: DatabaseOperations,
        style: object,
        tables: Sequence[str],
        *,
        reset_sequences: bool = False,
        allow_cascade: bool = False,
    ) -> list[str]:
        if not tables:
            return []
        assert not reset_sequences, "a DELETE flush keeps sequences"
        quoted = [self.quote_name(table) for table in tables]
        with self.connection.cursor() as cursor:
            cursor.execute(
                " UNION ALL ".join(
                    f"SELECT %s WHERE EXISTS (SELECT 1 FROM {q})" for q in quoted
                ),
                quoted,
            )
            return [f"DELETE FROM {q};" for (q,) in cursor.fetchall()]

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(DatabaseOperations, "sql_flush", sql_flush)
        yield


@pytest.fixture(scope="function")
def aws_credentials() -> None:
    """Mocked AWS Credentials for moto."""
    os.environ["AWS_ACCESS_KEY_ID"] = "testing"
    os.environ["AWS_SECRET_ACCESS_KEY"] = "testing"
    os.environ["AWS_SECURITY_TOKEN"] = "testing"
    os.environ["AWS_SESSION_TOKEN"] = "testing"
    os.environ["AWS_DEFAULT_REGION"] = "us-east-1"


@pytest.fixture(scope="function")
def s3(aws_credentials: None) -> Iterator[BaseClient]:
    with mock_aws():
        yield boto3.client("s3", region_name="us-east-1")


@pytest.fixture
def create_bucket1(s3: BaseClient) -> None:
    s3.create_bucket(Bucket="babanana")


@pytest.fixture
def create_bucket2(s3: BaseClient) -> None:
    s3.create_bucket(Bucket="cabanana")


def _wait_for_port(
    e: Deployment, service: str, container_port: int, deadline_seconds: float = 30.0
) -> int:
    """The host port docker published for ``service:container_port``, once the container is up."""
    deadline = time.monotonic() + deadline_seconds
    while True:
        try:
            return e.get_port(service, container_port)
        except PortNotFoundError:
            if time.monotonic() >= deadline:
                raise
            time.sleep(0.2)


@pytest.fixture(scope="session")
def backend_stack() -> Iterator[BackendStack]:
    docker_compose_path = os.path.join(
        os.path.dirname(__file__), "integration", "docker-compose.yaml"
    )

    # No `down()` before `up()`: `testing()` mints a fresh `dokker-test-<uuid>` project
    # every call, so downing it would only tear down the empty project this run just
    # named, never a predecessor. It read as protection and was a no-op.
    with testing(docker_compose_path) as e:
        e.up()

        # `initc` runs `rc alias set ... http://rustfs:9000` as its first step, but
        # compose only waits for rustfs's container to *start* (service_started), not
        # for it to accept connections — so without this it races rustfs and dies with
        # "connection refused". Gate it on rustfs's /health (200 once serving).
        # The host ports are *not* fixed (see the compose file): ask the running stack
        # which ones docker picked. `up()` can return before a container is running, and
        # compose prints nothing for one that is not up yet, so retry the lookup.
        rustfs_port = _wait_for_port(e, "rustfs", 9000)
        e.add_health_check(
            url=f"http://localhost:{rustfs_port}/health",
            service="rustfs",
            max_retries=30,
            timeout=1,  # ~30s total, matching the postgres deadline below
        )
        e.check_health()

        e.run("initc", command="python init.py")

        # The host port is *not* fixed: the compose file publishes 5432 with no host port,
        # so docker assigns a free one per run and this asks the running stack which it
        # got. That is the whole isolation story -- dokker mints a unique compose project
        # per run, but a pinned host port defeats it: two projects still cannot both bind
        # one host port, so every suite under mounts/ that pinned the same one collided
        # with its siblings and with any stack a crashed run left behind. `get_port` is
        # resolved inside the retry loop because `up()` can return before the container
        # is running.
        db_port = None
        deadline = time.monotonic() + 30
        while True:
            try:
                if db_port is None:
                    db_port = e.get_port("db", 5432)
                with psycopg.connect(
                    dbname="testdb",
                    user="test",
                    password="test",
                    host="localhost",
                    port=db_port,
                    connect_timeout=1,
                ) as connection:
                    with connection.cursor() as cursor:
                        cursor.execute("SELECT 1")
                break
            except (psycopg.OperationalError, PortNotFoundError):
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)

        # The suite builds its schema straight from the models (migrations disabled), so the
        # cube extension migration never runs here -- but CREATE TABLE for
        # Annotation.bbox_cube needs the type to exist. Install it into template1 so the test
        # database pytest-django creates from it inherits it, and into testdb itself for
        # anything connecting directly.
        for dbname in ("template1", "testdb"):
            with psycopg.connect(
                dbname=dbname,
                user="test",
                password="test",
                host="localhost",
                port=db_port,
                autocommit=True,
            ) as connection:
                connection.execute("CREATE EXTENSION IF NOT EXISTS cube")
                # Likewise `vector`: the dataset models' embedding columns need pgvector.
                connection.execute("CREATE EXTENSION IF NOT EXISTS vector")

        yield {"db": db_port, "rustfs": rustfs_port}


@pytest.fixture(scope="session", autouse=True)
def embedding_model_warm() -> Iterator[None]:
    """Load the embedding model once per session, outside any test's DB transaction.

    Every save of a dataset embeds its text, so the first one would otherwise pay the model
    load (a one-time download into the Hugging Face cache on a cold box) inside a test.
    """
    from embeddings import engine

    engine.warm_up()
    yield


@pytest.fixture(scope="session")
def django_db_modify_db_settings(backend_stack: BackendStack) -> Iterator[None]:
    """Start the backend services, and point Django at the ports they came up on.

    pytest-django calls this before creating the test database, which is the only window
    in which the port can be set: `settings_test` is imported long before any fixture runs,
    so it cannot know a port docker had not assigned yet. Its `PORT` is a placeholder for a
    hand-started stack; under pytest this is what decides where the connection goes.
    """
    from django.conf import settings

    settings.DATABASES["default"]["PORT"] = str(backend_stack["db"])
    settings.DATALAYER["port"] = backend_stack["rustfs"]
    yield


@pytest.fixture(scope="session")
def django_db_setup(
    django_db_setup: None, django_db_blocker: DjangoDbBlocker
) -> Iterator[None]:
    # Every transaction=True test teardown flushes the DB and re-fires
    # post_migrate, which rebuilds all contenttypes and permissions from the
    # model registry (~1s per test). The rows never change between tests, so
    # snapshot them once and swap the rebuild for a bulk re-insert with the
    # original pks (keeps guardian FKs and the ContentType pk cache valid).
    from django.contrib.auth.models import Permission
    from django.contrib.contenttypes.models import ContentType

    with django_db_blocker.unblock():
        contenttypes = list(ContentType.objects.all())
        permissions = list(Permission.objects.all())

    post_migrate.disconnect(
        dispatch_uid="django.contrib.auth.management.create_permissions"
    )
    post_migrate.disconnect(create_contenttypes)

    def restore_contenttypes_and_permissions(sender: object, **kwargs: object) -> None:
        # post_migrate fires once per app config on flush; restore once.
        if getattr(sender, "label", None) != "contenttypes":
            return
        ContentType.objects.bulk_create(contenttypes, ignore_conflicts=True)
        Permission.objects.bulk_create(permissions, ignore_conflicts=True)

    post_migrate.connect(
        restore_contenttypes_and_permissions,
        dispatch_uid="tests.restore_contenttypes_and_permissions",
    )
    yield

    # The async tests run sync ORM code in asgiref's executor threads, whose
    # connections outlive the tests and block dropping the test database
    # ("database is being accessed by other users"). Kill them before
    # pytest-django's teardown drops the database.
    from django.db import connections

    with django_db_blocker.unblock():
        with connections["default"].cursor() as cursor:
            cursor.execute(
                "SELECT pg_terminate_backend(pid) FROM pg_stat_activity "
                "WHERE datname = current_database() AND pid <> pg_backend_pid()"
            )
        connections.close_all()


@pytest.fixture(scope="function")
def authenticated_context(db: None, backend_stack: BackendStack) -> HttpContext:
    # Match the identity the static "test" token resolves to (see settings_test
    # STATIC_TOKENS + authentikate's token expansion), so the org/user on this
    # context is the same one the schema's AuthentikateExtension authenticates as
    # at resolve time — otherwise organization-scoped queries see no data.
    user, _ = User.objects.get_or_create(
        sub="1", iss="static_issuer", defaults={"username": "static_issuer_1"}
    )
    client, _ = Client.objects.get_or_create(client_id="oinsoins")
    org, _ = Organization.objects.get_or_create(identifier="static_issuer#static_org")
    membership, _ = Membership.objects.get_or_create(
        user=user,
        organization=org,
    )

    request = UniversalRequest(
        _extensions={"token": "test"},
        _client=client,  # type: ignore
        _user=user,  # type: ignore
        _organization=org,  # type: ignore
    )
    request.set_membership(membership)  # type: ignore

    return HttpContext(
        request=request,
        response=TemporalResponse(),
        headers={"Authorization": "Bearer test"},
        type="http",
    )


@pytest.fixture(scope="function")
def bot_context(db: None, backend_stack: BackendStack) -> HttpContext:
    """A non-admin user (static token "bottest") in the SAME org as authenticated_context.

    Holds only ``elektro_editor``: it passes the write gate but is not elektro's admin, so the delete
    guard actually applies to it -- the context used
    to exercise the denial path through GraphQL. Vendored from mikro's conftest.
    """
    user, _ = User.objects.get_or_create(
        sub="2", iss="static_issuer", defaults={"username": "static_issuer_2"}
    )
    client, _ = Client.objects.get_or_create(client_id="oinsoins")
    org, _ = Organization.objects.get_or_create(identifier="static_issuer#static_org")
    membership, _ = Membership.objects.get_or_create(
        user=user,
        organization=org,
        defaults={"roles": ["elektro_editor"]},
    )

    request = UniversalRequest(
        _extensions={"token": "bottest"},
        _client=client,  # type: ignore
        _user=user,  # type: ignore
        _organization=org,  # type: ignore
    )
    request.set_membership(membership)  # type: ignore

    return HttpContext(
        request=request,
        response=TemporalResponse(),
        headers={"Authorization": "Bearer bottest"},
        type="http",
    )


@pytest.fixture(scope="function")
def other_org_context(db: None, backend_stack: BackendStack) -> HttpContext:
    """A context for a user in a different organization (static token "othertest")."""
    user, _ = User.objects.get_or_create(
        sub="9", iss="static_issuer", defaults={"username": "static_issuer_9"}
    )
    client, _ = Client.objects.get_or_create(client_id="oinsoins")
    org, _ = Organization.objects.get_or_create(identifier="static_issuer#other_org")
    membership, _ = Membership.objects.get_or_create(
        user=user,
        organization=org,
    )

    request = UniversalRequest(
        _extensions={"token": "othertest"},
        _client=client,  # type: ignore
        _user=user,  # type: ignore
        _organization=org,  # type: ignore
    )
    request.set_membership(membership)  # type: ignore

    return HttpContext(
        request=request,
        response=TemporalResponse(),
        headers={"Authorization": "Bearer othertest"},
        type="http",
    )


@pytest.fixture(scope="function")
def same_user_other_org_context(db: None, backend_stack: BackendStack) -> HttpContext:
    """The user of ``authenticated_context`` (sub 1), acting in "other_org" (token "test-other-org")."""
    user, _ = User.objects.get_or_create(
        sub="1", iss="static_issuer", defaults={"username": "static_issuer_1"}
    )
    client, _ = Client.objects.get_or_create(client_id="oinsoins")
    org, _ = Organization.objects.get_or_create(identifier="static_issuer#other_org")
    membership, _ = Membership.objects.get_or_create(
        user=user,
        organization=org,
    )

    request = UniversalRequest(
        _extensions={"token": "test-other-org"},
        _client=client,  # type: ignore
        _user=user,  # type: ignore
        _organization=org,  # type: ignore
    )
    request.set_membership(membership)  # type: ignore

    return HttpContext(
        request=request,
        response=TemporalResponse(),
        headers={"Authorization": "Bearer test-other-org"},
        type="http",
    )


@pytest.fixture(scope="function")
def simple_api_context(db: None, backend_stack: BackendStack) -> HttpContext:
    user, _ = User.objects.get_or_create(
        sub="1", iss="static_issuer", defaults={"username": "static_issuer_1"}
    )
    client, _ = Client.objects.get_or_create(client_id="oinsoins")
    org, _ = Organization.objects.get_or_create(identifier="static_issuer#static_org")
    membership, _ = Membership.objects.get_or_create(
        user=user,
        organization=org,
    )

    request = UniversalRequest(
        _extensions={"token": "test"},
        _client=client,  # type: ignore
        _user=user,  # type: ignore
        _organization=org,  # type: ignore
    )
    request.set_membership(membership)  # type: ignore

    return HttpContext(
        request=request,
        response=TemporalResponse(),
        headers={"Authorization": "Bearer test"},
        type="http",
    )


# ---------------------------------------------------------------------------
# Mutation-test helpers: execute against the schema + build prerequisite rows.
# ---------------------------------------------------------------------------


def fresh_request(ctx: HttpContext) -> HttpContext:
    """A new request for the same identity.

    Per-request memos live on the context (kante's ``_loaders``): the placement search of an
    experiment is built once per request and reused by every view that asks. A test that
    executes two documents against one context object is therefore not making two requests,
    and would read the first one's answers back after a mutation changed them.
    """
    request = UniversalRequest(
        _extensions=dict(ctx.request._extensions),
        _client=ctx.request._client,
        _user=ctx.request._user,
        _organization=ctx.request._organization,
    )
    request.set_membership(ctx.request._membership)  # type: ignore[arg-type]
    return HttpContext(
        request=request, response=TemporalResponse(), headers=ctx.headers, type="http"
    )


def token_context(token: str) -> HttpContext:
    """A request presenting the static token ``token``, as a client sends it: nothing resolved yet."""
    return HttpContext(
        request=UniversalRequest(_extensions={}),
        response=TemporalResponse(),
        headers={"Authorization": f"Bearer {token}"},
        type="http",
    )


@pytest.fixture
def guest(
    db: None, authenticated_context: HttpContext, settings: SettingsWrapper
) -> Iterator[GuestFactory]:
    """``guest({key: roles})``: a context presenting a guest of the test organization (sub 20),
    granted those collaborations by their key, as lok lists them in the token's ``collabs``."""

    def mint(collaborations: Mapping[str, list[str]]) -> HttpContext:
        settings.AUTHENTIKATE = {
            **settings.AUTHENTIKATE,
            "static_tokens": {
                **settings.AUTHENTIKATE["static_tokens"],
                "guest": {
                    "sub": "20",
                    "roles": [],
                    "collabs": dict(collaborations),
                    "scope": "openid elektro_all",
                },
            },
        }
        authentikate_settings.cached_settings = None
        return token_context("guest")

    yield mint
    authentikate_settings.cached_settings = None


@pytest.fixture
def aexecute(authenticated_context: HttpContext) -> AExecute:
    """Run a GraphQL document against the schema, as one request, defaulting to the authed identity."""
    from elektro_server.schema import schema

    async def _run(
        query: str,
        variables: Mapping[str, object] | None = None,
        context: HttpContext | None = None,
    ) -> ExecutionResult:
        return await schema.execute(
            query,
            variable_values=dict(variables or {}),
            context_value=fresh_request(context or authenticated_context),
        )

    return _run


def zarr_v3_metadata(
    shape: Sequence[int], dimension_names: Sequence[str | None] | None = None
) -> dict[str, object]:
    """Minimal valid Zarr v3 array metadata -- enough for Datalayer.get_zarr_metadata.

    The server reads this and never a chunk, so a store is fully described by it: its shape
    is what an axis declaration is checked against, and its dimension names, when present,
    are what the declared axis names must agree with.
    """
    metadata: dict[str, object] = {
        "zarr_format": 3,
        "node_type": "array",
        "shape": list(shape),
        "data_type": "float64",
        "chunk_grid": {
            "name": "regular",
            "configuration": {"chunk_shape": list(shape)},
        },
        "chunk_key_encoding": {"name": "default"},
        "fill_value": 0,
        "codecs": [],
    }
    if dimension_names is not None:
        metadata["dimension_names"] = list(dimension_names)
    return metadata


# A one-dimensional signal: the one shape whose axes need no declaring (a single TIME axis).
ZARR_V3_METADATA = zarr_v3_metadata([8])


@pytest.fixture
def s3_client(backend_stack: BackendStack) -> BaseClient:
    """boto3 S3 client pointed at the compose RustFS (see settings_test.DATALAYER)."""
    from django.conf import settings

    dl = settings.DATALAYER
    client = boto3.client(
        "s3",
        aws_access_key_id=dl["access_key"],
        aws_secret_access_key=dl["secret_key"],
        endpoint_url=f"{dl['protocol']}://{dl['host']}:{dl['port']}",
        region_name=dl["region"],
        config=Config(signature_version="s3v4"),
    )
    # `initc` provisions these, but create-if-missing guards against init races.
    for bucket in ("zarr", "media", "parquet"):
        try:
            client.create_bucket(Bucket=bucket)
        except Exception:
            pass
    return client


@pytest.fixture
def zarr_store(
    authenticated_context: HttpContext, s3_client: BaseClient
) -> ZarrStoreFactory:
    """Factory: create a ZarrStore row and (by default) seed its zarr.json in RustFS."""

    @sync_to_async
    def _make(
        context: HttpContext | None = None,
        seed: bool = True,
        shape: Sequence[int] | None = None,
        dimension_names: Sequence[str | None] | None = None,
    ) -> ZarrStore:
        ctx = context or authenticated_context
        key = uuid.uuid4().hex
        store = ZarrStore.objects.create(
            organization=ctx.request.organization,
            key=key,
            bucket="zarr",
        )
        if seed:
            metadata = (
                zarr_v3_metadata(shape, dimension_names)
                if shape is not None
                else ZARR_V3_METADATA
            )
            s3_client.put_object(
                Bucket="zarr",
                Key=f"{key}/zarr.json",
                Body=json.dumps(metadata).encode("utf-8"),
            )
        return store

    return _make


CREATE_ARRAY_DATASET = """
mutation ($input: CreateArrayDatasetInput!) {
  createArrayDataset(input: $input) {
    id
    name
    shape
    axisNames
    valueUnit
    spec
    multiscale
    folder { id name }
    intrinsicSystem { id name axes { name type unit } }
    dataArrays { id level shape scaleMethod }
    anchors { id coordinates channelLabel { label } valueUnit { unit } }
  }
}
"""

#: The axes a store of a given rank is declared with when a test does not say: a recording.
_DEFAULT_AXES = {
    1: [{"name": "t", "type": "TIME"}],
    2: [{"name": "t", "type": "TIME"}, {"name": "c", "type": "CHANNEL"}],
}


@pytest.fixture
def create_array_dataset(
    aexecute: AExecute, zarr_store: ZarrStoreFactory
) -> CreateArrayDatasetFactory:
    """Factory: an array dataset made the way a client makes one -- a real zarr.json in RustFS, then ``createArrayDataset``.

    The first of the two steps every interpretation test takes: data enters here, and
    ``createSamplingLaw`` / ``createSession`` / a layer mutation then name it by id. Returns the mutation's payload,
    or the raw result when ``raw=True`` (for a test about a refusal).
    """

    @overload
    async def _make(
        name: str = "dataset",
        shape: Sequence[int] | None = None,
        *,
        axes: Sequence[Mapping[str, object]] | None = None,
        value_unit: str | None = None,
        anchors: Sequence[Mapping[str, object]] | None = None,
        levels: Sequence[tuple[Sequence[int], str | None]] | None = None,
        derived_from: object = None,
        folder: int | str | None = None,
        context: HttpContext | None = None,
        raw: Literal[False] = False,
    ) -> GraphQLData: ...

    @overload
    async def _make(
        name: str = "dataset",
        shape: Sequence[int] | None = None,
        *,
        axes: Sequence[Mapping[str, object]] | None = None,
        value_unit: str | None = None,
        anchors: Sequence[Mapping[str, object]] | None = None,
        levels: Sequence[tuple[Sequence[int], str | None]] | None = None,
        derived_from: object = None,
        folder: int | str | None = None,
        context: HttpContext | None = None,
        raw: Literal[True],
    ) -> ExecutionResult: ...

    async def _make(
        name: str = "dataset",
        shape: Sequence[int] | None = None,
        *,
        axes: Sequence[Mapping[str, object]] | None = None,
        value_unit: str | None = None,
        anchors: Sequence[Mapping[str, object]] | None = None,
        levels: Sequence[tuple[Sequence[int], str | None]] | None = None,
        derived_from: object = None,
        folder: int | str | None = None,
        context: HttpContext | None = None,
        raw: bool = False,
    ) -> GraphQLData | ExecutionResult:
        shape = list(shape or [1000])
        axes = axes or _DEFAULT_AXES[len(shape)]
        names = [str(axis["name"]) for axis in axes]
        store = await zarr_store(context=context, shape=shape, dimension_names=names)
        scales: list[dict[str, object]] = []
        for level, (level_shape, method) in enumerate(levels or [], start=1):
            level_store = await zarr_store(
                context=context, shape=list(level_shape), dimension_names=names
            )
            scales.append(
                {
                    "level": level,
                    "array": str(level_store.pk),
                    **({"scaleMethod": method} if method else {}),
                }
            )

        all_anchors: list[Mapping[str, object]] = list(anchors or [])
        if value_unit is not None:
            all_anchors.append({"axisAnchors": [], "valueUnit": {"unit": value_unit}})

        payload: dict[str, object] = {
            "data": str(store.pk),
            "scales": scales,
            "name": name,
            "axes": axes,
        }
        if all_anchors:
            payload["anchors"] = all_anchors
        if derived_from is not None:
            payload["derivedFrom"] = derived_from
        if folder is not None:
            payload["folder"] = str(folder)

        result = await aexecute(
            CREATE_ARRAY_DATASET, {"input": payload}, context=context
        )
        if raw:
            return result
        assert not result.errors, result.errors
        assert result.data is not None
        return result.data["createArrayDataset"]

    return _make


@pytest.fixture
def bigfile_store(
    authenticated_context: HttpContext, s3_client: BaseClient
) -> BigFileStoreFactory:
    """Factory: create a BigFileStore row and (by default) put its bytes in RustFS.

    ``fromFileLike`` reads the object's size off the store, so a file made from a store whose
    upload never happened is refused -- pass ``content=None`` for that case.
    """

    @sync_to_async
    def _make(
        context: HttpContext | None = None,
        content: bytes | None = b"elektro",
        **kwargs: object,
    ) -> BigFileStore:
        ctx = context or authenticated_context
        key = uuid.uuid4().hex
        store = BigFileStore.objects.create(
            organization=ctx.request.organization, key=key, bucket="media", **kwargs
        )
        if content is not None:
            s3_client.put_object(Bucket="media", Key=key, Body=content)
        return store

    return _make


@pytest.fixture
def make_dataset(authenticated_context: HttpContext) -> DatasetFactory:
    """Factory: create an ArrayDataset row with no grid and no levels -- for tests about filing and tenancy, not about the graph."""

    @sync_to_async
    def _make(
        context: HttpContext | None = None,
        name: str = "dataset",
        folder: Folder | None = None,
    ) -> ArrayDataset:
        ctx = context or authenticated_context
        return ArrayDataset.objects.create(
            name=name,
            folder=folder,
            creator=ctx.request.user,
            organization=ctx.request.organization,
        )

    return _make


@pytest.fixture
def make_neuron_model(authenticated_context: HttpContext) -> NeuronModelFactory:
    """Factory: create a NeuronModel row (unique hash per row), with the space it owns.

    The space is minted here too, exactly as ``create_neuron_model`` does: a model is a lineage
    container, so a row without one is a state the mutation never produces and every lineage
    read would have to special-case. One INDEX axis, nothing placeable.
    """
    from core.models import Axis, CoordinateSystem

    @sync_to_async
    def _make(
        context: HttpContext | None = None,
        name: str = "NeuronModel",
        json_model: Mapping[str, object] | None = None,
    ) -> NeuronModel:
        ctx = context or authenticated_context
        system = CoordinateSystem.objects.create(
            name=f"{name}/model",
            creator=ctx.request.user,
            organization=ctx.request.organization,
        )
        Axis.objects.create(
            coordinate_system=system, order=0, name="object", type="INDEX"
        )
        return NeuronModel.objects.create(
            name=name,
            hash=uuid.uuid4().hex,
            json_model=json_model if json_model is not None else {},
            creator=ctx.request.user,
            organization=ctx.request.organization,
            coordinate_system=system,
        )

    return _make


@pytest.fixture
def make_simulation_chain(
    authenticated_context: HttpContext,
) -> SimulationChainFactory:
    """Factory: a run of a NeuronModel -- a clock, and a recorded and an injected output, each timed onto it.

    Built the way ``createArrayDataset`` + ``createSession`` build it, without an object store (see
    ``tests/seed.py``): every dataset owns its sample grid and gets its own timing edge onto
    the run's one clock. ``timing`` picks how -- ``"sampling"`` for a sampling law (a fixed
    recording interval, the default) or ``"lookup"`` for a times dataset (a variable time step).

    Returns a namespace with .neuron_model/.clock, .recording and .stimulus (the two array
    datasets, carrying a ``SimulationState`` and a ``RecordingSite`` / ``StimulusSite`` on their
    whole-dataset anchor), .grid (the recording's sample grid), .stimulus_grid, and .time_dataset, which is
    None unless the run is timed by a lookup.
    """
    from core import models
    from core.logic import clocks
    from tests import seed

    @sync_to_async
    def _make(
        context: HttpContext | None = None,
        *,
        name: str = "sim",
        samples: int = 400,
        rate: str = "10 kHz",
        t_start: str = "0 ms",
        timing: str = "sampling",
        unit: str = "millisecond",
    ) -> SimulationChain:
        from kanne_server import scalars as quantities

        def parse(scalar: object, text: str) -> int:
            """A pint string, lowered to kanne's canonical integer exactly as the API boundary lowers it."""
            return quantities.SCALAR_MAP[scalar].parse_value(text)

        ctx = context or authenticated_context
        creation = seed._creation(ctx)
        nm_system = models.CoordinateSystem.objects.create(
            name="NeuronModel/model",
            creator=ctx.request.user,
            organization=ctx.request.organization,
        )
        models.Axis.objects.create(
            coordinate_system=nm_system, order=0, name="object", type="INDEX"
        )
        nm = models.NeuronModel.objects.create(
            name="NeuronModel",
            hash=uuid.uuid4().hex,
            json_model=seed.SOMA_MODEL,
            creator=ctx.request.user,
            organization=ctx.request.organization,
            coordinate_system=nm_system,
        )

        clock = clocks.create_clock(name=f"{name}/clock", unit=unit, ctx=creation)

        rec_dataset = seed._seed_array_dataset_sync(
            ctx, f"{name}/soma.v", seed.T_AXES, [[samples]], None, "mV", None
        )
        stim_dataset = seed._seed_array_dataset_sync(
            ctx, f"{name}/iclamp", seed.T_AXES, [[samples]], None, "nA", None
        )
        # What was run and where it was recorded are spokes on the datasets' own whole-dataset anchors, as createArrayDataset writes them.
        rec_anchor = models.CoordinateAnchor.objects.get_or_create(
            dataset=rec_dataset, coordinates={}
        )[0]
        models.RecordingSite.objects.create(
            anchor=rec_anchor,
            model=nm,
            kind="VOLTAGE",
            cell="soma",
            location="0",
            position=0.5,
        )
        stim_anchor = models.CoordinateAnchor.objects.get_or_create(
            dataset=stim_dataset, coordinates={}
        )[0]
        models.StimulusSite.objects.create(
            anchor=stim_anchor,
            model=nm,
            kind="CURRENT",
            cell="soma",
            location="0",
            position=0.5,
        )
        for anchor in (rec_anchor, stim_anchor):
            models.SimulationState.objects.create(
                anchor=anchor, model=nm, duration=parse(quantities.Duration, "40 ms")
            )
        rec, stim = rec_dataset, stim_dataset

        time_dataset = None
        if timing != "sampling":
            time_dataset = seed._seed_array_dataset_sync(
                ctx, f"{name}/times", seed.T_AXES, [[samples]], None, unit, None
            )
        # One edge per dataset, all onto the run's one clock.
        for dataset in (rec_dataset, stim_dataset):
            if time_dataset is None:
                clocks.write_sampling_law(
                    grid=dataset.coordinate_system,
                    clock=clock,
                    sampling_rate=parse(quantities.Frequency, rate),
                    t_start=parse(quantities.Duration, t_start),
                    ctx=creation,
                )
            else:
                clocks.write_time_lookup(
                    grid=dataset.coordinate_system,
                    clock=clock,
                    times=time_dataset,
                    input_axis="t",
                    ctx=creation,
                )

        return SimulationChain(
            neuron_model=nm,
            clock=clock,
            grid=rec_dataset.coordinate_system,
            stimulus_grid=stim_dataset.coordinate_system,
            recording=rec,
            stimulus=stim,
            time_dataset=time_dataset,
        )

    return _make


@pytest.fixture
def upload_zarr_to_grant(backend_stack: BackendStack) -> ZarrUploader:
    """Write a real Zarr v3 array straight to MinIO through obstore, using the
    credentials/bucket/key returned by a requestZarrUpload grant."""
    from django.conf import settings

    @sync_to_async
    def _upload(
        grant: Grant,
        shape: tuple[int, ...] = (4, 4),
        chunks: tuple[int, ...] = (4, 4),
    ) -> None:
        import numpy as np
        import zarr
        from obstore.store import S3Store
        from zarr.storage import ObjectStore

        dl = settings.DATALAYER
        kwargs = dict(
            prefix=grant["key"],
            access_key_id=grant["accessKey"],
            secret_access_key=grant["secretKey"],
            endpoint=f"{dl['protocol']}://{dl['host']}:{dl['port']}",
            region=dl.get("region", "us-east-1"),
            virtual_hosted_style_request=False,  # MinIO uses path-style addressing
            client_options={"allow_http": True},  # http:// endpoint
        )
        if grant.get("sessionToken"):
            kwargs["session_token"] = grant["sessionToken"]

        s3 = S3Store(grant["bucket"], **kwargs)
        arr = zarr.create_array(
            store=ObjectStore(s3), shape=shape, chunks=chunks, dtype="float64"
        )
        arr[:] = np.arange(int(np.prod(shape)), dtype="float64").reshape(shape)

    return _upload


@pytest.fixture
def read_zarr_from_grant(backend_stack: BackendStack) -> ZarrReader:
    """Read a Zarr array back from MinIO through obstore using the credentials/
    bucket/key returned by a requestZarrAccess grant. Returns the numpy array."""
    from django.conf import settings

    @sync_to_async
    def _read(grant: Grant) -> NDArray[Any]:
        import numpy as np
        import zarr
        from obstore.store import S3Store
        from zarr.storage import ObjectStore

        dl = settings.DATALAYER
        kwargs = dict(
            prefix=grant["key"],
            access_key_id=grant["accessKey"],
            secret_access_key=grant["secretKey"],
            endpoint=f"{dl['protocol']}://{dl['host']}:{dl['port']}",
            region=dl.get("region", "us-east-1"),
            virtual_hosted_style_request=False,
            client_options={"allow_http": True},
        )
        if grant.get("sessionToken"):
            kwargs["session_token"] = grant["sessionToken"]

        s3 = S3Store(grant["bucket"], **kwargs)
        arr = zarr.open_array(store=ObjectStore(s3, read_only=True), mode="r")
        # An ndarray already: zarr's annotation also admits a scalar and other array likes.
        return np.asarray(arr[:])

    return _read
