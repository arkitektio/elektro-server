from arkitekt_datalayer.models import BigFileStore, ParquetStore, SparseStore, ZarrStore  # noqa: F401  (re-exported, as in mikro)
from authentikate.models import Organization
from django.contrib.auth import get_user_model
from django.db import models
from django_choices_field import TextChoicesField
from koherent.fields import ProvenanceField

from core import enums
from kanne_server.fields import QuantityField


class ModelCollection(models.Model):
    """A ModelCollection is a collection of models,

    that are comparable to each other.


    """

    comparison = models.ForeignKey(
        "NeuronModel",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="comparing_collections",
    )
    name = models.CharField(
        max_length=1000, help_text="The name of the model collection"
    )
    description = models.CharField(max_length=1000, null=True, blank=True)
    creator = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        help_text="The user that created the model collection",
        null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        # Required: `core.scoping` filters on this column, so a row without one is invisible to every scoped read.
        related_name="model_collections",
        help_text="The organization that owns the model collection",
    )
    pinned_by = models.ManyToManyField(
        get_user_model(),
        related_name="pinned_model_collections",
        help_text="The users that have pinned the model collection",
    )
    models = models.ManyToManyField(
        "NeuronModel",
        related_name="model_collections",
        help_text="The models that are in the collection",
    )


class Mechanism(models.Model):
    """A membrane mechanism as data: a definition both engines run (Jaxley, NEURON via NMODL).

    ``definition`` is an ``elektro_mechanisms.MechanismDefinition``, validated on create and
    keyed by its ``hash`` (sha256 of the canonical form): the same dynamics are one row per
    organization, whatever their name or descriptions say.
    """

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="mechanisms",
        help_text="The organization that owns the mechanism",
    )
    name = models.CharField(
        max_length=1000, help_text="The mechanism's name, as models refer to it"
    )
    description = models.CharField(max_length=1000, null=True, blank=True)
    hash = models.CharField(
        max_length=64,
        help_text="sha256 of the definition's canonical form",
        db_index=True,
    )
    definition = models.JSONField(help_text="The MechanismDefinition, as JSON")
    source_mod = models.TextField(
        null=True,
        blank=True,
        help_text="The .mod text this definition was converted from",
    )
    converter = models.CharField(
        max_length=1000,
        null=True,
        blank=True,
        help_text="How the definition was made from source_mod, e.g. 'hand'",
    )
    conversion_check = models.JSONField(
        null=True,
        blank=True,
        help_text="The last check of this definition against source_mod",
    )
    validation = models.JSONField(
        null=True,
        blank=True,
        help_text="The last cross-engine check (Jaxley against NEURON)",
    )
    creator = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        null=True,
        help_text="The user that created the mechanism",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "hash"],
                name="one_mechanism_per_hash_per_organization",
            ),
        ]


class ModelWorkspace(models.Model):
    """A ModelWorkspace is a workspace for developing neuron models

    Within a workspace, a user can create and edit neuron models, as well as run simulations and analyze the results.
    Within a workspace models are expected to be comparable and to be iterated upon. A workspace can be shared with other users and AI agents who can then collaborate on the models within the workspace.



    """

    name = models.CharField(max_length=1000, help_text="The name of the workspace")
    description = models.CharField(max_length=1000, null=True, blank=True)
    creator = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        help_text="The user that created the workspace",
        null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    pinned_by = models.ManyToManyField(
        get_user_model(),
        related_name="pinned_workspaces",
        help_text="The users that have pinned the workspace",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        # Required: `core.scoping` filters on this column, so a row without one is invisible to every scoped read.
        related_name="model_workspaces",
        help_text="The organization that owns the workspace",
    )


class WorkspaceMapping(models.Model):
    """A WorkspaceMapping is a mapping between a neuron model and a workspace."""

    workspace = models.ForeignKey(
        ModelWorkspace,
        on_delete=models.CASCADE,
        related_name="mappings",
        help_text="The workspace that the mapping belongs to",
    )
    model = models.ForeignKey(
        "NeuronModel",
        on_delete=models.CASCADE,
        related_name="mappings",
        help_text="The neuron model that the mapping belongs to",
    )
    workspace_group = models.CharField(
        max_length=1000,
        help_text="The group of the workspace that the mapping belongs to (if its subdivided into groups)",
    )
    created_at = models.DateTimeField(auto_now_add=True)


class NeuronModel(models.Model):
    """A NEURON model
    that can be used t simulate a neuron
    """

    mechanisms = models.ManyToManyField(
        Mechanism,
        related_name="neuron_models",
        help_text="The mechanism definitions this model pins, one per name its config uses",
    )
    # **No `parent` column.** A model derived from another used to say so with a self-FK, which
    # was the only literal parent-column lineage left in the schema and the weaker of the two
    # mechanisms this service carries: it recorded no `validity`, no `value_relation` and no
    # provenance, it was never exposed in GraphQL, and `lineageGraph` could not see it because a
    # model was not a container. A model's ancestry is now a `Transformation` edge out of
    # `coordinate_system`, read by the same walks that answer for every other container.
    hash = models.CharField(
        max_length=1000,
        help_text="The hash of the model",
        db_index=True,
    )
    json_model = models.JSONField(
        help_text="The json model of the neuron",
        default=dict,
        blank=True,
    )
    name = models.CharField(max_length=1000, help_text="The name of the model")
    description = models.CharField(max_length=1000, null=True, blank=True)
    creator = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        help_text="The user that created the model",
        null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    pinned_by = models.ManyToManyField(
        get_user_model(),
        related_name="pinned_models",
        help_text="The users that have pinned the model",
    )

    # A real column. Three reasons, in order of force: a unique constraint can only reference
    # local columns, so "one model per hash per org" needs it; a `CoordinateSystem`'s organization is
    # required and single-valued, so a row shared across orgs could not own a space; and
    # `core.scoping._find_org_path` takes the *first* required FK that reaches an organization
    # and caches the answer process-wide, so a second required FK would make it
    # declaration-order-dependent. A local column short-circuits that walk entirely.
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="neuron_models",
        help_text="The organization that owns the model",
    )

    # The model's own space: one node of the coordinate graph, so that a model can be a lineage
    # node like every other container. Its axes say nothing placeable -- one INDEX axis, exactly
    # as a table with no coordinate columns gets -- so every edge touching it is UNMAPPABLE, which
    # is the honest record of "this model came from that one, and no geometry crosses".
    coordinate_system = models.ForeignKey(
        "core.CoordinateSystem",
        on_delete=models.PROTECT,
        # Nullable in the database only because the `historical*` twin carries rows written
        # before this column existed, and a history row must be allowed to say "not
        # recorded". Every write path sets it, so a live row never has none.
        null=True,
        blank=True,
        related_name="neuron_models",
        help_text="The coordinate system this model owns. Its derivation edges are its lineage",
    )

    provenance = ProvenanceField()

    class Meta:
        """Meta options for the neuron model."""

        constraints = [
            # Was `unique=True` on `hash` alone, which made a config globally unique and let one
            # org's create match -- and overwrite -- another org's row through the unscoped
            # `update_or_create` in `create_neuron_model`. Strictly weaker than what it replaces,
            # so every existing row satisfies it.
            models.UniqueConstraint(
                fields=["organization", "hash"],
                name="one_model_per_hash_per_organization",
            ),
        ]


class FitSpec(models.Model):
    """Which values of a neuron model a fit may change, and the bounds it keeps each in.

    The model stays one set of values; a fitted model is a new model derived from its parent,
    the target and the spec. ``free`` is a list of ``FreeValueInputModel``, in the order of the
    fit's value vector, keyed with the model's hash by ``hash``.
    """

    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="fit_specs",
        help_text="The organization that owns the fit spec",
    )
    neuron_model = models.ForeignKey(
        NeuronModel,
        on_delete=models.CASCADE,
        related_name="fit_specs",
        help_text="The model whose values it frees",
    )
    name = models.CharField(max_length=1000, help_text="The fit spec's name")
    description = models.CharField(max_length=1000, null=True, blank=True)
    hash = models.CharField(
        max_length=64,
        help_text="sha256 of the model's hash and the free values",
        db_index=True,
    )
    free = models.JSONField(help_text="The free values and their bounds, in order")
    creator = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        null=True,
        help_text="The user that created the fit spec",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    # Its own space, as a model's: so a fitted model's lineage can name the spec it was fitted with.
    coordinate_system = models.ForeignKey(
        "core.CoordinateSystem",
        on_delete=models.PROTECT,
        related_name="fit_specs",
        help_text="The coordinate system this fit spec owns. Its edges are lineage only",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["organization", "hash"],
                name="one_fit_spec_per_hash_per_organization",
            ),
        ]


class Experiment(models.Model):
    """A composition of recordings and stimuli laid out on one timeline. mikro's Scene, over time.

    ``world`` is *which* space the experiment composes over -- by default a clock in seconds
    with no epoch, because trial-aligned time has no wall clock -- and it is always set. It is
    deliberately not ownership: an experiment adopts a space and never owns it, several
    experiments may share one, and deleting an experiment never deletes it.

    The experiment carries no time facts of its own. Where a recording sits in it is an edge
    from the recording's clock into ``world``; how much of it is shown is a lens.
    """

    name = models.CharField(max_length=1000, help_text="The name of the experiment")
    description = models.CharField(max_length=1000, null=True, blank=True)
    creator = models.ForeignKey(
        get_user_model(),
        on_delete=models.CASCADE,
        help_text="The user that created the experiment",
        null=True,
    )
    created_at = models.DateTimeField(auto_now_add=True)
    pinned_by = models.ManyToManyField(
        get_user_model(),
        related_name="pinned_experiments",
        blank=True,
        help_text="The users that have pinned the experiment",
    )
    organization = models.ForeignKey(
        Organization,
        on_delete=models.CASCADE,
        related_name="experiments",
        help_text="The organization that owns the experiment",
    )
    world = models.ForeignKey(
        "core.CoordinateSystem",
        on_delete=models.RESTRICT,
        # Nullable only for the `historical*` twin. Every write path sets it.
        null=True,
        blank=True,
        related_name="experiments",
        help_text="The space this experiment composes over: its timeline. Adopted, never owned",
    )
    provenance = ProvenanceField()

    class Meta:
        ordering = ["-created_at"]

    def __str__(self) -> str:
        return f"Experiment {self.pk}: {self.name}"


class ExperimentLayer(models.Model):
    """One thing drawn in an experiment, and how. mikro's ``Layer``, for time series.

    **Exactly one source**, and the kind says which: a ``lens`` (TRACE, HEATMAP, WAVEFORM -- an
    array dataset drawn as lines, as an image, or as per-unit templates), a ``sparse_dataset``
    (SPIKES -- a raster), a ``table_dataset`` (EVENTS, SERIES, POINT -- rows drawn as marks, as a
    line, or as points in space) or an ``annotation_collection`` (ANNOTATION). mikro checks that in its mutations only; here a CheckConstraint states it
    too, because a layer naming two sources would be placed by whichever the reader asked.

    **No time column**, as there was none on the views this replaced. Where the data sits is an
    edge from its clock into the experiment's world -- one per clock, so everything timed
    against that clock moves together -- and how much of an array is shown is the lens'
    slices. A spikes or events layer has no lens and shows its whole dataset; windowing it is
    the viewer's business, not a second selection vocabulary on the server.

    Everything past the compositing fields is **render state**, per kind, and like mikro's it
    is a flat set of nullable columns rather than a JSON blob: each is read by exactly one kind
    and ignored by the others.
    """

    experiment = models.ForeignKey(
        Experiment,
        on_delete=models.CASCADE,
        related_name="layers",
        help_text="The experiment this layer is drawn in",
    )
    kind = TextChoicesField(
        choices_enum=enums.ExperimentLayerKindChoices,
        help_text="How this layer draws its data, and so which source it has",
    )
    name = models.CharField(
        max_length=1000,
        null=True,
        blank=True,
        help_text="A display name. Defaults to the source's name",
    )
    blending = TextChoicesField(
        choices_enum=enums.BlendingChoices,
        # NORMAL, not mikro's ADDITIVE: a trace is a line in its own lane, drawn over whatever
        # is beneath it. Summing two voltages' pixels means nothing.
        default=enums.BlendingChoices.NORMAL.value,
        help_text="How this layer composites over the layers below it",
    )
    opacity = models.FloatField(default=1.0, help_text="The layer's opacity, 0 to 1")
    visible = models.BooleanField(default=True, help_text="Whether the layer is shown")
    order = models.IntegerField(
        default=0,
        help_text="The position of the layer within its experiment, top to bottom",
    )

    # -- the source: exactly one, matching `kind` ---------------------------------------------
    lens = models.ForeignKey(
        "core.Lens",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="experiment_layers",
        help_text="(trace) The selection of an array dataset this layer draws",
    )
    sparse_dataset = models.ForeignKey(
        "core.SparseDataset",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="experiment_layers",
        help_text="(spikes) The spike raster this layer draws",
    )
    table_dataset = models.ForeignKey(
        "core.TableDataset",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="experiment_layers",
        help_text="(events) The event table this layer draws",
    )
    annotation_collection = models.ForeignKey(
        "core.AnnotationCollection",
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name="experiment_layers",
        help_text="(annotation) The annotation collection whose marks this layer draws",
    )

    # -- trace ----------------------------------------------------------------------------------
    channel_index = models.IntegerField(
        null=True,
        blank=True,
        help_text="(trace) The one channel of the lens' CHANNEL axis to draw; null draws every channel, stacked",
    )
    clim_min = models.FloatField(
        null=True,
        blank=True,
        help_text="(trace) The bottom of the value range, in the dataset's value unit; (spikes, amplitude) the bottom of the colormap. Null reads it from the value histogram",
    )
    clim_max = models.FloatField(
        null=True,
        blank=True,
        help_text="(trace) The top of the value range, in the dataset's value unit; (spikes, amplitude) the top of the colormap. Null reads it from the value histogram",
    )
    line_width = models.FloatField(
        null=True, blank=True, help_text="(trace) The line width, in screen pixels"
    )
    channel_coloring = TextChoicesField(
        choices_enum=enums.ChannelColoringChoices,
        default=enums.ChannelColoringChoices.OVERLAY.value,
        # A database default too, so the build before this one keeps inserting layers.
        db_default=enums.ChannelColoringChoices.OVERLAY.value,
        help_text="(trace) When the channels each get their own colour: only where they share a plot, always, or never",
    )

    # -- shared by the drawing kinds -----------------------------------------------------------
    color = models.JSONField(
        null=True,
        blank=True,
        help_text="(trace, spikes, events) The base colour as RGBA, 0-255. Null lets the viewer choose",
    )
    colormap = TextChoicesField(
        choices_enum=enums.ColorMapChoices,
        null=True,
        blank=True,
        help_text="(spikes, events) The colormap an active colour-by or an amplitude is drawn through",
    )

    # -- spikes ---------------------------------------------------------------------------------
    tick_height = models.FloatField(
        null=True,
        blank=True,
        help_text="(spikes) A spike tick's height as a fraction of its unit's row, 0 to 1",
    )
    row_order_column = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="(spikes) A column of the table identifying the unit axis to order the rows by (depth, channel); null keeps unit index order",
    )
    value_mode = TextChoicesField(
        choices_enum=enums.SpikeValueModeChoices,
        default=enums.SpikeValueModeChoices.PRESENCE.value,
        help_text="(spikes) What a nonzero value means: one spike, or its amplitude",
    )
    rate_bin = QuantityField(
        base_unit="picosecond",
        null=True,
        blank=True,
        help_text="(spikes) Draw a firing-rate histogram at this bin width instead of a raster. Null draws the raster",
    )
    spike_color_bys = models.JSONField(
        default=list,
        blank=True,
        help_text="(spikes) The colour pickers over the unit table, each a column-backed colouring; which one is active is `active_color_by`",
    )
    spike_filter_bys = models.JSONField(
        default=list,
        blank=True,
        help_text="(spikes) The filter pickers over the unit table; which apply is `active_filter_bys`",
    )

    # -- heatmap --------------------------------------------------------------------------------
    row_axis = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="(heatmap) The lens axis drawn down the image; null resolves to its FREQUENCY axis, else CHANNEL, else INDEX",
    )
    gamma = models.FloatField(
        null=True,
        blank=True,
        help_text="(heatmap) The gamma the colour range is drawn through; null is linear",
    )

    # -- series ---------------------------------------------------------------------------------
    value_column = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="(series) The numeric column drawn as the line's value",
    )
    interpolation = TextChoicesField(
        choices_enum=enums.SeriesInterpolationChoices,
        default=enums.SeriesInterpolationChoices.LINEAR.value,
        help_text="(series) How consecutive rows are joined",
    )

    # -- waveform -------------------------------------------------------------------------------
    unit_axis = models.CharField(
        max_length=100,
        null=True,
        blank=True,
        help_text="(waveform) The lens axis enumerating the units; null resolves to its INDEX axis",
    )

    # -- point ----------------------------------------------------------------------------------
    point_size = models.FloatField(
        null=True, blank=True, help_text="(point) A point's size, in screen pixels"
    )
    size_column = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="(point) A numeric column scaling each point's size",
    )

    # -- events, series and point: a table's rows ----------------------------------------------
    stop_column = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="(events) A column whose values end each row's interval, in the TIME column's unit; null draws instants",
    )
    label_column = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="(events) A column naming each row, drawn beside its mark",
    )
    lane_column = models.CharField(
        max_length=255,
        null=True,
        blank=True,
        help_text="(events) A categorical column giving each distinct value its own lane; null draws one lane",
    )
    table_color_bys = models.JSONField(
        default=list,
        blank=True,
        help_text="(events, series, point) The colour pickers over the table and what it references; which one is active is `active_color_by`",
    )
    table_filter_bys = models.JSONField(
        default=list,
        blank=True,
        help_text="(events, series, point) The filter pickers over the table and what it references; which apply is `active_filter_bys`",
    )

    # -- picker state (mikro's rule: one active index per layer, whatever its kind) -------------
    active_color_by = models.PositiveSmallIntegerField(
        null=True,
        blank=True,
        help_text="The index of the colour picker in use; null colours by `color`",
    )
    active_filter_bys = models.JSONField(
        default=list, blank=True, help_text="The indices of the filter pickers in use"
    )

    provenance = ProvenanceField()

    class Meta:
        ordering = ["order", "id"]
        constraints = [
            # elektro: mikro enforces "exactly one source" in its mutations only.
            models.CheckConstraint(
                condition=(
                    models.Q(
                        kind__in=[
                            enums.ExperimentLayerKindChoices.TRACE.value,
                            enums.ExperimentLayerKindChoices.HEATMAP.value,
                            enums.ExperimentLayerKindChoices.WAVEFORM.value,
                        ],
                        lens__isnull=False,
                        sparse_dataset__isnull=True,
                        table_dataset__isnull=True,
                        annotation_collection__isnull=True,
                    )
                    | models.Q(
                        kind=enums.ExperimentLayerKindChoices.SPIKES.value,
                        lens__isnull=True,
                        sparse_dataset__isnull=False,
                        table_dataset__isnull=True,
                        annotation_collection__isnull=True,
                    )
                    | models.Q(
                        kind__in=[
                            enums.ExperimentLayerKindChoices.EVENTS.value,
                            enums.ExperimentLayerKindChoices.SERIES.value,
                            enums.ExperimentLayerKindChoices.POINT.value,
                        ],
                        lens__isnull=True,
                        sparse_dataset__isnull=True,
                        table_dataset__isnull=False,
                        annotation_collection__isnull=True,
                    )
                    | models.Q(
                        kind=enums.ExperimentLayerKindChoices.ANNOTATION.value,
                        lens__isnull=True,
                        sparse_dataset__isnull=True,
                        table_dataset__isnull=True,
                        annotation_collection__isnull=False,
                    )
                ),
                name="experiment_layer_has_the_source_its_kind_names",
            ),
            # One layer per annotation collection per experiment, as there was one view: per-shape
            # styling lives on the annotations themselves.
            models.UniqueConstraint(
                fields=["experiment", "annotation_collection"],
                condition=models.Q(annotation_collection__isnull=False),
                name="one_layer_per_collection_per_experiment",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.kind} layer {self.pk} in experiment {self.experiment_id}"


# isort: off
# The submodules register their models in this order (Django's app registry keeps it).
from core.models.coords import Axis, CoordinateSystem, Transformation  # noqa: E402,F401  (re-exported via core.models)
from core.models.folder import File, FileLink, Folder, FolderManager  # noqa: E402,F401
from core.models.array_dataset import (  # noqa: E402,F401
    AcquisitionMetadata,
    ArrayDataset,
    ChannelLabel,
    CoordinateAnchor,
    DataArray,
    Lens,
    RecordingSite,
    RigState,
    SimulationState,
    StimulusSite,
    ValueHistogram,
    ValueUnit,
)
from core.models.annotation import Annotation, AnnotationCollection  # noqa: E402,F401
from core.models.table_dataset import Column, TableDataset  # noqa: E402,F401
from core.models.sparse_dataset import SparseArray, SparseAxisReference, SparseDataset  # noqa: E402,F401

# Last, once every model above exists: connects the receivers in core/signals.py.
from core import signals  # noqa: E402,F401
# isort: on
