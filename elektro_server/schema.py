from typing import Annotated, Any, cast

import kante
import strawberry
import strawberry_django
from arkitekt_datalayer import mutations as datalayer_mutations
from arkitekt_datalayer import scalars as datalayer_scalars
from arkitekt_datalayer.datalayer import load_config
from arkitekt_service.collaborations import graphql as collaboration_types
from arkitekt_service.graphql import (
    CollaborationGate,
    TelemetryExtension,
    annotate_schema,
)
from authentikate.strawberry import AuthExtension, AuthSubscribeExtension
from authentikate.strawberry.extension import AuthentikateExtension
from django.db.models import QuerySet
from kante.types import Info
from koherent.strawberry.extension import KoherentExtension
from strawberry import ID as StrawberryID
from strawberry.schema.config import StrawberryConfig
from strawberry.types.field import StrawberryField
from strawberry_django.fields.field import StrawberryDjangoField
from strawberry_django.mutations.fields import DjangoMutationBase
from strawberry_django.optimizer import DjangoOptimizerExtension
from strawberry_django.pagination import OffsetPaginationInput

from core import filters as core_filters
from core import models, mutations, queries, scoping, subscriptions, types
from core import scalars as core_scalars
from core.base_models.type.graphql.topology import Section
from core.input_unions import unionElementOf
from core.inputs.coords import derived_from_union_types, transform_union_types
from core.inputs.file_link import file_link_union_types
from core.inputs.identification import identification_union_types
from core.logic import file_duplicates
from core.logic import sites as sites_logic
from core.types.coords import transformation_types
from core.types.layers import layer_types
from elektro_server.contract import EDITOR, MODELER
from elektro_server.logs import QuietErrorsSchema
from elektro_server.service import service as elektro_service
from kanne_server import scalars as kanne_scalars

ID = Annotated[
    StrawberryID, strawberry.argument(description="The unique identifier of an object")
]


def field(scope: str = "elektro_read", **kwargs: Any) -> Any:  # noqa: ANN401 -- as strawberry_django.field: the value of `x: T = field()`
    "A field an app needs ``scope`` for (``elektro_read``, unless it says otherwise)."
    return strawberry_django.field(extensions=[AuthExtension(scopes=[scope])], **kwargs)


class CreatedByCallerField(StrawberryDjangoField):
    """A list field narrowed to rows the caller created -- the `my*` fields.

    A field class rather than a resolver, because a resolver makes strawberry_django drop the
    filters/ordering/pagination arguments. Organization scoping still comes from the type's
    ``get_queryset``, which the parent runs.
    """

    def get_queryset(self, queryset: QuerySet, info: Info, **kwargs: Any) -> QuerySet:
        # Narrow before the parent paginates: a sliced queryset can no longer be filtered.
        return super().get_queryset(
            queryset.filter(creator=info.context.request.user), info, **kwargs
        )


#: The collaborations of elektro's objects, which a guest of the organization is granted.
collaboration_api = collaboration_types.resolvers(
    fetch=lambda model, id, info: scoping.get_for_org(model, info, id=id)
)


@strawberry.type
class Query:
    # --- The coordinate graph ---------------------------------------------------------
    coordinate_systems: list[types.CoordinateSystem] = field(
        description="List coordinate systems: the nodes of the coordinate graph -- a dataset's sample grid, a clock, an experiment's world"
    )
    transformations: list[types.Transformation] = field(
        description="List transformations: the directed edges of the coordinate graph -- a sampling law, a time lookup, an offset, a derivation. Compose them client-side; the server never stores a composed path, because the same dataset can sit in two experiments under two offsets"
    )
    lenses: list[types.Lens] = field(
        description="List lenses: immutable selections over a dataset -- a sweep, an epoch window, a run of channels"
    )

    @field(description="Get a single coordinate system by ID")
    def coordinate_system(self, info: Info, id: ID) -> types.CoordinateSystem:
        """One coordinate system, scoped to the request's organization."""
        return scoping.get_for_org(models.CoordinateSystem, info, id=id)

    @field(description="Get a single transformation by ID")
    def transformation(self, info: Info, id: ID) -> types.Transformation:
        """One transformation, scoped to the request's organization."""
        return scoping.get_for_org(models.Transformation, info, id=id)

    @field(description="Get a single lens by ID")
    def lens(self, info: Info, id: ID) -> types.Lens:
        """One lens, scoped to the request's organization through its dataset."""
        return scoping.get_for_org(models.Lens, info, id=id)

    coordinate_graph = field(
        resolver=queries.coordinate_graph,
        description="Walk the coordinate graph out from one system: every coordinate system it reaches and every top-level edge between them. Reachability is undirected by default (an edge pointing into the system relates to it as much as one pointing out); `direction` follows edges one way only, so a walk does not cross a shared world into everything else registered there. The edges keep their true direction, and nothing is composed -- what the list queries cannot answer is 'which edges relate to *this* one', because relatedness is transitive and a filter is not",
    )
    lineage_graph = field(
        resolver=queries.lineage_graph,
        description="Walk the *derivation* edges out from one dataset and return its provenance component: everything this data was computed from, everything computed from it, transitively in both directions, and the edges between them. Distinct from `coordinateGraph`, which walks every edge touching a space -- a registration there drags in every other dataset on the same clock, which is a neighbourhood rather than a lineage. Nodes are datasets, not spaces: a dataset's sample grid and its lenses are one node in a provenance story. Kind-blind, so an UNMAPPABLE edge is included; filter on `kind` for the chain that actually places things. Root it at any dataset's coordinate system",
    )

    array_datasets: list[types.ArrayDataset] = field(
        description="List array datasets: N-dimensional arrays with named dimensions and anchored metadata -- a recording, a stimulus, a vector of sample times, a unit's waveform templates"
    )
    table_datasets: list[types.TableDataset] = field(
        description="List table datasets: parquet-backed tables -- event lists, trial tables, a sorter's unit table. One with a TIME coordinate column is drawn as an events layer"
    )
    sparse_datasets: list[types.SparseDataset] = field(
        description="List sparse datasets: sparse matrices -- a spike raster of units by samples is one, drawn as a spikes layer"
    )
    layers: list[types.ExperimentLayer] = field(
        filters=core_filters.ExperimentLayerFilter,
        pagination=True,
        description="List the layers of experiments: traces, spike rasters, event tables and annotation collections, each drawn in one experiment",
    )
    data_arrays: list[types.DataArray] = field(
        description="List data arrays: the multiscale zarr arrays backing array datasets"
    )
    coordinate_anchors: list[types.CoordinateAnchor] = field(
        description="List coordinate anchors: the hubs pinning a value unit, a channel label or the rig state to coordinates of an array, table or sparse dataset"
    )
    file_links: list[types.FileLink] = field(
        description="List file links: which file a container was read from, or written to"
    )
    annotation_collections: list[types.AnnotationCollection] = field(
        description="List annotation collections: named sets of marks, each owning the coordinate system they are drawn in"
    )
    annotations: list[types.Annotation] = field(
        description="List annotations: events, epochs and measurements, each in its collection's coordinate system"
    )
    folders: list[types.Folder] = field(
        description="List folders (collections of array, table and sparse datasets, annotation collections and files)"
    )
    myfolders: list[types.Folder] = field(
        field_cls=CreatedByCallerField,
        description="List folders created by the current user",
    )
    experiments: list[types.Experiment] = field()
    neuron_models: list[types.NeuronModel] = field()
    model_collections: list[types.ModelCollection] = field()
    model_workspaces: list[types.ModelWorkspace] = field()
    workspace_mappings: list[types.WorkspaceMapping] = field()

    files: list[types.File] = field()
    myfiles: list[types.File] = field(field_cls=CreatedByCallerField)
    children = field(
        resolver=queries.children,
        description="List everything filed in a folder: its sub-folders, files, array, table and sparse datasets and annotation collections",
    )

    collaborations: list[collaboration_types.Collaboration] = field(
        resolver=collaboration_api.collaborations,
        description="List the organization's collaborations: what a guest granted one sees of it (a guest: the collaborations granted to them)",
    )
    collaboration: collaboration_types.Collaboration = field(
        resolver=collaboration_api.collaboration,
        description="Get a single collaboration by its key (lok's): what was put in it here",
    )
    collaborations_stats: collaboration_types.CollaborationStats = field(
        resolver=collaboration_api.collaborations_stats,
        description="Count the collaborations `collaborations` lists, and the objects in them",
    )

    mechanisms: list[types.Mechanism] = field()
    mechanism: types.Mechanism = field()
    fit_specs: list[types.FitSpec] = field(
        description="List fit specs: which values of a model a fit may change"
    )
    fit_spec: types.FitSpec = field(description="Get one fit spec")
    preflight_delete_fit_spec = field(
        resolver=queries.preflight_delete_fit_spec,
        description="What deleting a fit spec would cost, without deleting it: the fitted models whose link to it, and the fit recorded there, the delete would erase",
    )

    @field(permission_classes=[], description="Returns a list of cells in a model")
    def cells(
        self,
        info: Info,
        modelId: ID,
        ids: list[ID] | None = None,
        search: str | None = None,
    ) -> list[types.Cell]:
        model = scoping.get_for_org(models.NeuronModel, info, id=modelId)
        l = sites_logic.config_of(model)

        if search:
            return [cell for cell in l.cells if search in cell.id]
        if ids:
            return [cell for cell in l.cells if cell.id in ids]

        return l.cells

    @field(
        description="Get one cell of a neuron model by its compound id, 'model:cell' (see `Cell.compoundId`)"
    )
    def cell(self, info: Info, id: ID) -> types.Cell:
        model_id, cell_id = sites_logic.parse_compound_id(id, parts=2)
        return sites_logic.cell_of(
            scoping.get_for_org(models.NeuronModel, info, id=model_id), cell_id
        )

    @field(
        description="Get one section of a cell of a neuron model by its compound id, 'model:cell:section' (see `Section.compoundId`)"
    )
    def section(self, info: Info, id: ID) -> Section:
        model_id, cell_id, section_id = sites_logic.parse_compound_id(id, parts=3)
        return sites_logic.section_of(
            scoping.get_for_org(models.NeuronModel, info, id=model_id),
            cell_id,
            section_id,
        )

    @field(
        permission_classes=[],
        description="The sections of one cell of a neuron model, read from the model's config",
    )
    def sections(
        self,
        info: Info,
        modelId: ID,
        cellId: ID,
        ids: list[ID] | None = None,
        search: str | None = None,
    ) -> list["Section"]:
        """Get all cells"""
        model = scoping.get_for_org(models.NeuronModel, info, id=modelId)
        l = sites_logic.config_of(model)

        for cell in l.cells:
            if cell.id == cellId:
                if search:
                    return [
                        section
                        for section in cell.topology.sections
                        if search in section.id
                    ]
                if ids:
                    return [
                        section
                        for section in cell.topology.sections
                        if section.id in ids
                    ]

                return cell.topology.sections

        raise ValueError(f"Cell with ID {cellId} not found in model {modelId}")

    @field(description="Get a single table dataset by ID")
    def table_dataset(self, info: Info, id: ID) -> types.TableDataset:
        return scoping.get_for_org(models.TableDataset, info, id=id)

    @field(description="Get a single sparse dataset by ID")
    def sparse_dataset(self, info: Info, id: ID) -> types.SparseDataset:
        return scoping.get_for_org(models.SparseDataset, info, id=id)

    @field(description="Get a single experiment layer by ID")
    def layer(self, info: Info, id: ID) -> types.ExperimentLayer:
        return scoping.get_for_org(models.ExperimentLayer, info, id=id)

    @field()
    def experiment(self, info: Info, id: ID) -> types.Experiment:
        """Get all experiments"""
        return scoping.get_for_org(models.Experiment, info, id=id)

    @field()
    def model_collection(self, info: Info, id: ID) -> types.ModelCollection:
        """Get all model collections"""
        return scoping.get_for_org(models.ModelCollection, info, id=id)

    @field()
    def model_workspace(self, info: Info, id: ID) -> types.ModelWorkspace:
        """Get a single model workspace by id"""
        return scoping.get_for_org(models.ModelWorkspace, info, id=id)

    @field()
    def workspace_mapping(self, info: Info, id: ID) -> types.WorkspaceMapping:
        """Get a single workspace mapping by id"""
        return scoping.get_for_org(models.WorkspaceMapping, info, id=id)

    @field(permission_classes=[], description="Get a single array dataset by ID")
    def array_dataset(self, info: Info, id: ID) -> types.ArrayDataset:
        return scoping.get_for_org(models.ArrayDataset, info, id=id)

    @field(permission_classes=[], description="Get a single data array by ID")
    def data_array(self, info: Info, id: ID) -> types.DataArray:
        return scoping.get_for_org(models.DataArray, info, id=id)

    @field(permission_classes=[], description="Get a single file link by ID")
    def file_link(self, info: Info, id: ID) -> types.FileLink:
        return scoping.get_for_org(models.FileLink, info, id=id)

    @field(permission_classes=[], description="Returns a single neuron model by ID")
    def neuron_model(self, info: Info, id: ID) -> types.NeuronModel:
        return scoping.get_for_org(models.NeuronModel, info, id=id)

    @field(description="Get a single annotation collection by ID")
    def annotation_collection(self, info: Info, id: ID) -> types.AnnotationCollection:
        """One annotation collection, scoped to the request's organization."""
        return scoping.get_for_org(models.AnnotationCollection, info, id=id)

    @field(description="Get a single annotation by ID")
    def annotation(self, info: Info, id: ID) -> types.Annotation:
        """One annotation, scoped to the request's organization through its collection."""
        return scoping.get_for_org(models.Annotation, info, id=id)

    nearest_annotations = field(
        resolver=queries.nearest_annotations,
        description="The k annotations of one collection nearest to a point -- the events nearest an instant -- by cube distance between the point and each annotation's bounding box (GiST-accelerated; 0 inside the box). Scoped to one collection because boxes only compare within one frame; the point is in the collection's own coordinate order",
    )

    @field(permission_classes=[])
    def file(self, info: Info, id: ID) -> types.File:
        return scoping.get_for_org(models.File, info, id=id)

    @field(
        permission_classes=[],
        description=(
            "The files of this organization that may already hold a file a client is about to upload: the same size and the same `sample` (the SHA-256 of the "
            "size and the first, middle and last 4 MiB -- `BigFileStore.sample`). A candidate, not a proof: a candidate whose `store.digest` is known can be compared "
            "with the client's own digest of the whole file. Oldest first"
        ),
    )
    def file_candidates(
        self, info: Info, size: datalayer_scalars.ByteCount, sample: str
    ) -> list[types.File]:
        return cast(
            list[types.File],
            list(
                file_duplicates.candidates(
                    scoping.for_org(models.File, info), int(size), sample
                )
            ),
        )

    @field(
        permission_classes=[],
        description=(
            "The sets of files of this organization holding the same bytes (the same `store.digest` and size), most redundant bytes first. Files whose digest is "
            "still owed are in none: `digest_bigfiles` records it"
        ),
    )
    def file_duplicate_groups(
        self, info: Info, pagination: OffsetPaginationInput | None = None
    ) -> list[types.DuplicateFileGroup]:
        offset = (pagination.offset or 0) if pagination else 0
        limit = (
            pagination.limit
            if pagination and pagination.limit is not None and pagination.limit >= 0
            else None
        )
        return [
            types.DuplicateFileGroup(
                digest=group.digest,
                size=datalayer_scalars.ByteCount(group.size),
                files=cast(list[types.File], group.files),
                redundant_bytes=datalayer_scalars.ByteCount(group.redundant_bytes),
            )
            for group in file_duplicates.groups(
                scoping.for_org(models.File, info), offset=offset, limit=limit
            )
        ]

    @field(permission_classes=[], description="Get a single folder by ID")
    def folder(self, info: Info, id: ID) -> types.Folder:
        return scoping.get_for_org(models.Folder, info, id=id)


def mutation(
    scope: str = "elektro_write",
    roles: list[str] | None = None,
    guests: bool = False,
    **kwargs: Any,
) -> DjangoMutationBase:
    """A write: an app needs ``scope`` for it, a member one of ``roles`` (``elektro_editor`` unless it says
    otherwise; ``elektro_admin`` holds every role).

    ``guests`` opens it to guests of the organization holding the roles in one of their collaborations:
    the resolver then holds them to what is in such a collaboration (``require_in_collaboration``); every
    other mutation refuses a guest (authentikate's ``SCOPED_READ_ONLY``).
    """
    return strawberry_django.mutation(
        extensions=[
            AuthExtension(
                scopes=[scope], any_role_of=roles or [EDITOR], allow_scoped=guests
            )
        ],
        **kwargs,
    )


def access_mutation(**kwargs: Any) -> DjangoMutationBase:
    """A mutation that hands out read credentials: a read, for whoever may see what it reads."""
    return kante.django_mutation(
        extensions=[AuthExtension(scopes=["elektro_read"])], **kwargs
    )


def upload_mutation(**kwargs: Any) -> DjangoMutationBase:
    """A mutation that hands out (or finishes) upload credentials: gated by ``datalayer.upload_roles``.

    Holding any one of the configured roles is enough (``elektro_editor`` when none are configured). Read
    once, at schema build -- a change to the config takes a restart, like every other setting.
    """
    roles = load_config().upload_roles or [EDITOR]
    return kante.django_mutation(
        extensions=[AuthExtension(scopes=["elektro_write"], any_role_of=roles)],
        **kwargs,
    )


def subscription(**kwargs: Any) -> StrawberryField:
    """A subscription: what it streams is read, so an app needs ``elektro_read`` for it."""
    return strawberry.subscription(
        extensions=[AuthSubscribeExtension(scopes=["elektro_read"])], **kwargs
    )


#: Who builds neuron models: an editor, or a modeler who may do nothing else.
MODELING_ROLES = [EDITOR, MODELER]


@strawberry.type
class Mutation:
    # --- Collaborations ----------------------------------------------------
    add_to_collaboration = mutation(
        scope="elektro_share",
        resolver=collaboration_api.add_to_collaboration,
        description="Put an object in a collaboration (lok's, by its key), with what it needs to be seen: an experiment brings the data its layers draw, a dataset its stores, its spaces and their edges, and its anchors. The collaboration's row here is made the first time something is put in",
    )
    add_many_to_collaboration = mutation(
        scope="elektro_share",
        resolver=collaboration_api.add_many_to_collaboration,
        description="Put several objects in a collaboration (by its key) at once, a whole before its parts, each with what it needs to be seen: all of them, or none",
    )
    share_workflow = mutation(
        scope="elektro_share",
        resolver=collaboration_api.share_workflow,
        description="Put what a workflow (its root task) created in elektro in a collaboration, as it is now: what it makes later is not. A part of something made before the workflow, and not shared, is left out and reported; `dryRun` only says what would be put in",
    )
    remove_from_collaboration = mutation(
        scope="elektro_share",
        resolver=collaboration_api.remove_from_collaboration,
        description="Take an object out of a collaboration, with what it brought that nothing else there needs",
    )
    delete_collaboration = mutation(
        scope="elektro_share",
        resolver=collaboration_api.delete_collaboration,
        description="Take everything elektro put in a collaboration (by its key) out of it: whoever was granted it sees nothing of it here any more. lok's collaboration, and its grants, stay",
    )

    # --- Datalayer actions -------------------------------------------------
    # One block per store type. Each exposes: upload (request + finish),
    # single-object read access, and (where available) an organization-wide
    # "general" read access grant.

    # Media
    request_media_upload = upload_mutation(
        description="Upload media and return a URL for access",
        resolver=datalayer_mutations.request_media_upload,
    )
    finish_media_upload = upload_mutation(
        description="Finalize a media upload after the client has written the object",
        resolver=datalayer_mutations.finish_media_upload,
    )
    refresh_media_upload = upload_mutation(
        description="Reissue upload credentials for a media upload still in flight, to the same key, so a write that outlives its credentials carries on. Only the uploader may, never for a finished store, and never past the upload's time limit",
        resolver=datalayer_mutations.refresh_media_upload,
    )
    request_media_access = access_mutation(
        description="Request temporary S3 read credentials for a media file",
        resolver=datalayer_mutations.request_media_access,
    )
    request_general_media_access = access_mutation(
        description="Request temporary S3 read credentials for media files in the organization",
        resolver=datalayer_mutations.request_general_media_access,
    )
    refresh_bigfile_upload = upload_mutation(
        description="Reissue upload credentials for a bigfile upload still in flight, to the same key, so a write that outlives its credentials carries on. Only the uploader may, never for a finished store, and never past the upload's time limit",
        resolver=datalayer_mutations.refresh_bigfile_upload,
    )

    # Big files
    request_bigfile_upload = upload_mutation(
        description="Request an upload grant for a big file store",
        resolver=datalayer_mutations.request_bigfile_upload,
    )
    refresh_zarr_upload = upload_mutation(
        description="Reissue upload credentials for a zarr upload still in flight, to the same key, so a write that outlives its credentials carries on. Only the uploader may, never for a finished store, and never past the upload's time limit",
        resolver=datalayer_mutations.refresh_zarr_upload,
    )
    finish_bigfile_upload = upload_mutation(
        description="Finalize a big file upload after the client has written the object",
        resolver=datalayer_mutations.finish_bigfile_upload,
    )
    request_bigfile_access = access_mutation(
        description="Request temporary S3 read credentials for a big file",
        resolver=datalayer_mutations.request_bigfile_access,
    )
    refresh_parquet_upload = upload_mutation(
        description="Reissue upload credentials for a parquet upload still in flight, to the same key, so a write that outlives its credentials carries on. Only the uploader may, never for a finished store, and never past the upload's time limit",
        resolver=datalayer_mutations.refresh_parquet_upload,
    )

    # Zarr
    request_zarr_upload = upload_mutation(
        description="Request an upload grant for a Zarr store",
        resolver=datalayer_mutations.request_zarr_upload,
    )
    finish_zarr_upload = upload_mutation(
        description="Finalize a Zarr upload after the client has written the object",
        resolver=datalayer_mutations.finish_zarr_upload,
    )
    request_zarr_access = access_mutation(
        description="Request temporary S3 read credentials for a Zarr store",
        resolver=datalayer_mutations.request_zarr_access,
    )
    request_general_zarr_access = access_mutation(
        description="Request temporary S3 read credentials for Zarr stores in the organization",
        resolver=datalayer_mutations.request_general_zarr_access,
    )

    # Parquet
    request_parquet_upload = upload_mutation(
        description="Request an upload grant for a Parquet store",
        resolver=datalayer_mutations.request_parquet_upload,
    )
    finish_parquet_upload = upload_mutation(
        description="Finalize a Parquet upload after the client has written the object",
        resolver=datalayer_mutations.finish_parquet_upload,
    )
    request_parquet_access = access_mutation(
        description="Request temporary S3 read credentials for a Parquet file",
        resolver=datalayer_mutations.request_parquet_access,
    )
    request_general_parquet_access = access_mutation(
        description="Request temporary S3 read credentials for Parquet files in the organization",
        resolver=datalayer_mutations.request_general_parquet_access,
    )

    # Sparse
    request_sparse_upload = upload_mutation(
        description=(
            "Request an upload grant for a sparse store. The grant covers the whole prefix, so one request authorizes the group's metadata and all three of its arrays. It declares "
            "nothing about the matrix: the group states its encoding, shape and chunking, and the server reads them when the upload is finished"
        ),
        resolver=datalayer_mutations.request_sparse_upload,
    )
    finish_sparse_upload = upload_mutation(
        description=(
            "Finalize a sparse upload, which is when the group's own metadata is read. A missing encoding, a missing array, or an `indptr` whose length contradicts the declared shape "
            "are all refused here -- that is what an interrupted upload looks like, and catching it now beats a reader discovering it later"
        ),
        resolver=datalayer_mutations.finish_sparse_upload,
    )
    refresh_sparse_upload = upload_mutation(
        description=(
            "Reissue upload credentials for a sparse store whose upload is still in flight, for the reason `refreshZarrUpload` exists: three chunked arrays of a large matrix take "
            "long enough that a write can outlive its session token. Refuses a store that is already populated -- that is an overwrite, not a resumption"
        ),
        resolver=datalayer_mutations.refresh_sparse_upload,
    )
    request_sparse_access = access_mutation(
        description="Request temporary S3 read credentials for a sparse store. Covers the whole prefix, because a lookup needs `indptr` before it knows which range of `data` to fetch",
        resolver=datalayer_mutations.request_sparse_access,
    )
    request_general_sparse_access = access_mutation(
        description="Request temporary S3 read credentials for sparse stores in the organization",
        resolver=datalayer_mutations.request_general_sparse_access,
    )

    create_array_dataset = mutation(
        resolver=mutations.create_array_dataset,
        description=(
            "Create a new dataset from array-like data, with its pyramid levels, optional coordinate anchors (a value unit, channel labels, the rig state) and derivation edges. "
            "One of the three ways data enters (with createTableDataset and createSparseDataset): when its samples were taken is said afterwards, by an edge onto a clock (`createSamplingLaw`), "
            "and what it is drawn as by an experiment layer"
        ),
    )
    update_array_dataset = mutation(
        resolver=mutations.update_array_dataset,
        description="Rename a dataset or redescribe it -- the whole of what is editable, and audited on `provenanceEntries`. Its arrays, axes and coordinate systems are fixed at creation; a recomputation is a new dataset",
    )
    delete_array_dataset = mutation(
        resolver=mutations.delete_array_dataset,
        description="Delete an existing array dataset, with its levels, its lenses, every interpretation of it, and the coordinate systems nothing else lives in. Its stores are flagged, not deleted: `purge_orphaned_stores` collects them after a grace period",
    )
    delete_data_array = mutation(
        resolver=mutations.delete_data_array,
        description="Delete one downsampled level of a dataset. Level 0 cannot be deleted: it is the dataset",
    )
    create_coordinate_anchor = mutation(
        resolver=mutations.create_coordinate_anchor,
        description=(
            "Attach metadata spokes to an array, table or sparse dataset after ingest: the rig state, acquisition metadata, a value histogram, a channel label, a recording or "
            "stimulus site, or the simulation state, pinned to some of its coordinates. Get-or-create on (container, coordinates): a second call at the same coordinates adds its "
            "spokes to the one anchor, and a spoke stated twice is replaced. A value unit is array-only: a table's units are its columns'"
        ),
    )

    # --- Tables and sparse matrices (vendored from mikro) ---------------------------------
    create_table_dataset = mutation(
        resolver=mutations.create_table_dataset,
        description=(
            "Create a table dataset from an uploaded parquet store: every column declared in file order, checked against the file. Columns with an `axisType` become the axes of "
            "the table's own coordinate system -- a TIME column makes it an event table, placeable on a clock. `identifiedBy` on a column says what its values are: a DATASET "
            "whose contents are the ids (a FIELD edge), or a TABLE whose rows they are (a foreign key -- a spike's unit id referencing the unit table)"
        ),
    )
    update_table_dataset = mutation(
        resolver=mutations.update_table_dataset,
        description="Rename a table dataset or redescribe it. Its store, columns and coordinate system are fixed at creation",
    )
    delete_table_dataset = mutation(
        resolver=mutations.delete_table_dataset,
        description="Delete a table dataset, and the coordinate system it owned if nothing else lives in it. Refused while a layer's picker or a column elsewhere references it",
    )
    create_sparse_dataset = mutation(
        resolver=mutations.create_sparse_dataset,
        description=(
            "Create a sparse dataset from an uploaded sparse store. Each INDEX axis says what its positions are through `identifiedBy`; one axis may be TIME (elektro's own) -- a "
            "spike raster's samples, identified by nothing and placed on a clock with `createSamplingLaw`. The spec, shape and layouts are read from the store, never declared"
        ),
    )
    update_sparse_dataset = mutation(
        resolver=mutations.update_sparse_dataset,
        description="Rename a sparse dataset or redescribe it. Its store, axes and coordinate system are fixed at creation",
    )
    delete_sparse_dataset = mutation(
        resolver=mutations.delete_sparse_dataset,
        description="Delete a sparse dataset, and the coordinate system it owned if nothing else lives in it. Refused while a layer's picker names it",
    )

    # --- Timing: samples onto clocks, clocks onto clocks ---------------------------------
    create_sampling_law = mutation(
        resolver=mutations.create_sampling_law,
        description="Time a sample grid (an array dataset's, or a spike raster's) on a clock: one BY_DIMENSION edge stating `t = sample / samplingRate + tStart`, in the clock's unit. Refused when the grid is already timed on that clock",
    )
    create_session = mutation(
        resolver=mutations.create_session,
        description=(
            "Time the named array datasets onto one clock -- a new one, or an existing one for a second batch -- one sampling law (or time lookup) each: a recording session, or one run "
            "of a neuron model. Refused unless every dataset has a TIME axis with the same number of samples, and unless the simulated outputs on the clock agree on what was run"
        ),
    )
    create_clock_offset = mutation(
        resolver=mutations.create_clock_offset,
        description="Place one clock on another -- a segment in its session, a session or a run in an experiment's world -- with one offset edge shared by everything timed on it. Refused when the two are already related",
    )

    create_mechanism = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.create_mechanism,
        description="Create a mechanism from its definition. Idempotent: the same dynamics return the existing mechanism",
    )
    record_mechanism_check = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.record_mechanism_check,
        description="Store the latest conversion or cross-engine check of a mechanism",
    )

    create_neuron_model = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.create_neuron_model,
        description="Create a new neuron model",
    )
    create_fit_spec = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.create_fit_spec,
        description="Say which values of a neuron model a fit may change, each within bounds. Idempotent: the same values of the same model return the existing spec",
    )

    # --- Guarded deletes ---------------------------------------------------
    # One delete per model. Each enforces the deletion guard (core.guards):
    # elektro's admins, the original task assigner, or the creator may delete;
    # sub-objects defer the check to their governing anchor.
    delete_model_collection = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.delete_model_collection,
        description="Delete an existing model collection",
    )
    delete_model_workspace = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.delete_model_workspace,
        description="Delete an existing model workspace",
    )
    delete_workspace_mapping = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.delete_workspace_mapping,
        description="Delete an existing workspace mapping",
    )
    delete_mechanism = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.delete_mechanism,
        description="Delete an existing mechanism",
    )
    delete_neuron_model = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.delete_neuron_model,
        description="Delete an existing neuron model and its fit specs",
    )
    delete_fit_spec = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.delete_fit_spec,
        description="Delete a fit spec",
    )
    delete_experiment = mutation(
        resolver=mutations.delete_experiment,
        description="Delete an experiment and its layers. Its world and everything drawn in it stay",
    )

    from_file_like = mutation(
        resolver=mutations.from_file_like,
        description="Create a file from file-like data",
    )
    delete_file = mutation(
        resolver=mutations.delete_file, description="Delete an existing file"
    )
    link_file = mutation(
        resolver=mutations.link_file,
        description="Record a link between a file and the data it encodes, after both already exist",
    )
    unlink_file = mutation(
        resolver=mutations.unlink_file,
        description="Delete a file link. Neither the file nor the container is touched",
    )

    create_model_collection = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.create_model_collection,
        description="Create a new model collection",
    )

    # ModelWorkspace — a shared space for collaboratively developing neuron models.
    create_model_workspace = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.create_model_workspace,
        description="Create a new model workspace",
    )
    update_model_workspace = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.update_model_workspace,
        description="Update an existing model workspace",
    )
    pin_model_workspace = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.pin_model_workspace,
        description="Pin or unpin a model workspace for the current user",
    )
    add_models_to_workspace = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.add_models_to_workspace,
        description="Add neuron models to a workspace (optionally into a group)",
    )
    remove_models_from_workspace = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.remove_models_from_workspace,
        description="Remove neuron models from a workspace",
    )
    update_workspace_mapping = mutation(
        scope="elektro_models",
        roles=MODELING_ROLES,
        resolver=mutations.update_workspace_mapping,
        description="Update a workspace mapping (e.g. change its group)",
    )

    # Folder
    create_folder = mutation(
        resolver=mutations.create_folder,
        description="Create a new folder to organize data",
    )
    ensure_folder = mutation(
        resolver=mutations.ensure_folder,
        description="Create a new folder to organize data, or return the one the current user already has under this name and parent",
    )
    update_folder = mutation(
        resolver=mutations.update_folder, description="Update folder metadata"
    )
    revert_folder = mutation(
        resolver=mutations.revert_folder,
        description="Revert folder to a previous version",
    )
    pin_folder = mutation(
        resolver=mutations.pin_folder, description="Pin a folder for quick access"
    )
    delete_folder = mutation(
        resolver=mutations.delete_folder,
        description="Delete an existing folder. What was filed in it is unfiled, not deleted",
    )
    put_folders_in_folder = mutation(
        resolver=mutations.put_folders_in_folder,
        description="Add folders as children of another folder",
    )
    release_folders_from_folder = mutation(
        resolver=mutations.release_folders_from_folder,
        description="Remove folders from being children of another folder",
    )
    put_files_in_folder = mutation(
        resolver=mutations.put_files_in_folder, description="File files in a folder"
    )
    release_files_from_folder = mutation(
        resolver=mutations.release_files_from_folder,
        description="Take files out of a folder",
    )
    put_array_datasets_in_folder = mutation(
        resolver=mutations.put_array_datasets_in_folder,
        description="File array datasets in a folder. Only root data is filed explicitly: a derived dataset follows its primary parent, and moving the parent moves it",
    )
    release_array_datasets_from_folder = mutation(
        resolver=mutations.release_array_datasets_from_folder,
        description="Take array datasets out of a folder",
    )
    put_annotation_collections_in_folder = mutation(
        resolver=mutations.put_annotation_collections_in_folder,
        description="File annotation collections in a folder",
    )
    release_annotation_collections_from_folder = mutation(
        resolver=mutations.release_annotation_collections_from_folder,
        description="Take annotation collections out of a folder",
    )
    put_table_datasets_in_folder = mutation(
        resolver=mutations.put_table_datasets_in_folder,
        description="File table datasets in a folder. A derived table follows its primary parent",
    )
    release_table_datasets_from_folder = mutation(
        resolver=mutations.release_table_datasets_from_folder,
        description="Take table datasets out of a folder",
    )
    put_sparse_datasets_in_folder = mutation(
        resolver=mutations.put_sparse_datasets_in_folder,
        description="File sparse datasets in a folder. A derived matrix follows its primary parent",
    )
    release_sparse_datasets_from_folder = mutation(
        resolver=mutations.release_sparse_datasets_from_folder,
        description="Take sparse datasets out of a folder",
    )

    # --- Experiments and their layers (mikro's scenes and layers, over time) --------------
    create_experiment = mutation(
        resolver=mutations.create_experiment,
        description="Create an empty experiment over a world: an existing space it adopts, or one minted for it. Fill it with the layer mutations",
    )
    create_experiment_from_coordinate_system = mutation(
        resolver=mutations.create_experiment_from_coordinate_system,
        description="Create an experiment over a coordinate system -- a session's or a run's clock -- with a layer for every trace, spike raster, event table and annotation collection laid out on it. Authors no edges",
    )
    update_experiment = mutation(
        resolver=mutations.update_experiment,
        description="Rename or redescribe an experiment",
    )
    create_layer = mutation(
        resolver=mutations.create_layer,
        description="Add a layer of any kind to an experiment, with default render settings",
    )
    update_layer = mutation(
        resolver=mutations.update_layer,
        description="Restyle any layer's compositing: name, blending, opacity, visibility, order",
    )
    delete_layer = mutation(
        resolver=mutations.delete_layer,
        description="Remove a layer from its experiment. What it drew is untouched",
    )
    create_trace_layer = mutation(
        resolver=mutations.create_trace_layer,
        description="Draw an array dataset as a trace: a lens over it (or a `window` of time, lowered to one), and how its lines look",
    )
    update_trace_layer = mutation(
        resolver=mutations.update_trace_layer,
        description="Restyle a trace layer, or point it at another lens",
    )
    create_spikes_layer = mutation(
        resolver=mutations.create_spikes_layer,
        description="Draw a spike raster: a tick per spike and a row per unit, coloured and ordered by the unit table",
    )
    update_spikes_layer = mutation(
        resolver=mutations.update_spikes_layer,
        description="Restyle a spikes layer, or point it at another raster",
    )
    create_events_layer = mutation(
        resolver=mutations.create_events_layer,
        description="Draw an event table: a mark per row at its TIME column, or an interval with `stopColumn`",
    )
    update_events_layer = mutation(
        resolver=mutations.update_events_layer,
        description="Restyle an events layer, or point it at another table",
    )
    create_annotation_layer = mutation(
        resolver=mutations.create_annotation_layer,
        description="Draw an annotation collection's marks in an experiment",
    )
    create_heatmap_layer = mutation(
        resolver=mutations.create_heatmap_layer,
        description="Draw an array dataset as an image, time across and one other axis down: a spectrogram, a depth or CSD plot",
    )
    update_heatmap_layer = mutation(
        resolver=mutations.update_heatmap_layer,
        description="Restyle a heatmap layer, or point it at another lens",
    )
    create_series_layer = mutation(
        resolver=mutations.create_series_layer,
        description="Draw a numeric column of a table with a TIME column as a line over time",
    )
    update_series_layer = mutation(
        resolver=mutations.update_series_layer, description="Restyle a series layer"
    )
    create_waveform_layer = mutation(
        resolver=mutations.create_waveform_layer,
        description="Draw per-unit waveform templates in peri-spike time, coloured by the raster's units table",
    )
    update_waveform_layer = mutation(
        resolver=mutations.update_waveform_layer, description="Restyle a waveform layer"
    )
    create_point_layer = mutation(
        resolver=mutations.create_point_layer,
        description="Draw a table placed in space -- a channel map, units at their positions -- as a point per row",
    )
    update_point_layer = mutation(
        resolver=mutations.update_point_layer, description="Restyle a point layer"
    )

    # --- Annotations ------------------------------------------------------------------
    create_annotation_collection = mutation(
        resolver=mutations.create_annotation_collection,
        description="Create an annotation collection, in a coordinate system of its own, optionally related to what its shapes are drawn over: a dataset's sample grid, a segment's clock. The common path for a timeline -- drawing on an experiment -- goes through createAnnotation instead, which mints the experiment's collection on first use",
    )
    delete_annotation_collection = mutation(
        resolver=mutations.delete_annotation_collection,
        description="Delete an annotation collection. Its annotations, its experiment layers and the drawing space it owned go with it; what it was drawn over is untouched",
    )
    create_annotation = mutation(
        guests=True,
        resolver=mutations.create_annotation,
        description="Draw an annotation into a collection, or onto an experiment (exactly one of the two). Drawing on an experiment finds its annotation collection or mints it on first use: a coordinate system copying the world's axes, an identity registration into the world, and one annotation layer",
    )
    create_annotations = mutation(
        guests=True,
        resolver=mutations.create_annotations,
        description="Draw many annotations in one call -- a detector's whole output. One collection resolve, one chain resolve, one insert",
    )
    update_annotation = mutation(
        resolver=mutations.update_annotation,
        description="Edit an annotation. Only the supplied fields change; new vectors re-derive the bounding box",
    )
    delete_annotation = mutation(
        resolver=mutations.delete_annotation,
        description="Delete an annotation. Its collection, and the space it was drawn in, stay",
    )

    # --- The coordinate graph ---------------------------------------------------------
    create_coordinate_system = mutation(
        resolver=mutations.create_coordinate_system,
        description="Create a SHARED coordinate system (a space nothing lives in: a clock, a world) and, in one call, author the edges registering any number of sources (datasets, lenses, coordinate systems) into it",
    )
    update_coordinate_system = mutation(
        resolver=mutations.update_coordinate_system,
        description="Rename a shared coordinate system or anchor its clock. Shared spaces only -- a space data lives in is described by that data, and where data sits is an edge (updateTransformation), not a property of the space",
    )
    delete_coordinate_system = mutation(
        resolver=mutations.delete_coordinate_system,
        description="Delete an unused shared coordinate system. Refused while data lives in it, while anything is laid out over it (an experiment), or while any transformation edge touches it. This is the only door a shared space leaves through -- deleting an experiment never deletes one",
    )
    clear_coordinate_system = mutation(
        resolver=mutations.clear_coordinate_system,
        description="Delete every registration INTO a shared space in one call, returning the deleted edge ids. The space, whatever is laid out over it (its layers drop to UNREGISTERED) and the space's own claims into wider spaces all survive",
    )
    delete_orphaned_coordinate_systems = mutation(
        resolver=mutations.delete_orphaned_coordinate_systems,
        description="Delete every orphaned shared space in the organization -- nothing living in it, nothing laid out over it, no edge touching it -- and return the deleted ids. Org admins sweep every orphan; anyone else sweeps only their own",
    )
    create_transformation = mutation(
        resolver=mutations.create_transformation,
        description="Create one edge of the coordinate graph, mapping an input coordinate system to an output one. This is where a sampling law is corrected, two clocks are synchronised, and a recording is registered into a world",
    )
    update_transformation = mutation(
        resolver=mutations.update_transformation,
        description="Refine a transformation's parameters in place. Everything that looks through the edge moves with it, because nothing stores a composed path",
    )
    delete_transformation = mutation(
        resolver=mutations.delete_transformation,
        description="Delete an existing transformation. A wrapper takes its children with it",
    )
    delete_registration = mutation(
        resolver=mutations.delete_registration,
        description="Un-register a source from a space by naming the source and the space rather than the edge. Deletes every edge from the source's spaces into that one -- rivals are allowed, so there is no single edge to mean -- and returns their ids. An UNMAPPABLE declaration is not a placement and is never matched",
    )
    create_lens = mutation(
        resolver=mutations.create_lens,
        description="Create a lens: an immutable selection over a dataset. A sliced lens gets its own coordinate system and the derived edge recording the shift",
    )
    delete_lens = mutation(
        resolver=mutations.delete_lens,
        description="Delete a lens, and the coordinate system it owned if it was sliced",
    )


@strawberry.type
class Subscription:
    """The root subscription type"""

    array_datasets = subscription(
        resolver=subscriptions.array_datasets,
        description="Subscribe to the array datasets of this organization, or of one of its folders, as they are created, updated and deleted",
    )
    files = subscription(
        resolver=subscriptions.files, description="Subscribe to real-time file updates"
    )


class Schema(QuietErrorsSchema, kante.Schema):
    """kante.Schema, logging expected resolver errors as one line and bugs with a traceback (see logs.py)."""


schema = Schema(
    query=Query,
    subscription=Subscription,
    mutation=Mutation,
    extensions=[
        TelemetryExtension,
        AuthentikateExtension,
        # A guest of the organization is handed only what is in their collaborations.
        CollaborationGate,
        KoherentExtension,
        # `only` optimization off, as in mikro: column pruning drops `Transformation.kind`, the
        # discriminator every concrete transformation type's `is_type_of` reads, so the read is
        # deferred and refreshed per row on the event-loop thread. The prefetch/select_related
        # half of the optimizer, which is where the query count is won, stays on.
        # A factory, not an instance: strawberry builds a fresh extension per request.
        lambda: DjangoOptimizerExtension(enable_only_optimization=False),
    ],
    # Types reachable only through an interface, or referenced by no field at all, are not
    # discovered by strawberry: left out of this list they vanish from the SDL with no error.
    types=[
        *transformation_types,
        *transform_union_types,
        *derived_from_union_types,
        *file_link_union_types,
        *identification_union_types,
        *layer_types,
    ],
    schema_directives=[unionElementOf],
    config=StrawberryConfig(
        scalar_map={
            **core_scalars.SCALAR_MAP,
            **datalayer_scalars.SCALAR_MAP,
            **kanne_scalars.SCALAR_MAP,
        }
    ),
)

# Which structure each type is (`@identified`), and, behind the gate, that elektro lets guests in.
annotate_schema(schema, elektro_service)
