"""elektro v2 drops v1: mod environments, their mechanisms, and every neuron model built on them.

A model's sites and simulation states cascade with it; its own space (PROTECT) is deleted after
it, taking its lineage edges. The datasets stay, as plain data. The environment zips are left to
`purge_orphaned_stores`.
"""

from django.db import migrations


def drop_v1(apps, schema_editor):
    NeuronModel = apps.get_model("core", "NeuronModel")
    CoordinateSystem = apps.get_model("core", "CoordinateSystem")
    spaces = list(
        NeuronModel.objects.exclude(coordinate_system=None).values_list(
            "coordinate_system_id", flat=True
        )
    )
    NeuronModel.objects.all().delete()
    CoordinateSystem.objects.filter(pk__in=spaces).delete()
    apps.get_model("core", "Mechanism").objects.all().delete()
    apps.get_model("core", "ModEnvironment").objects.all().delete()


class Migration(migrations.Migration):
    dependencies = [("core", "0003_trace_channel_coloring")]

    operations = [migrations.RunPython(drop_v1, migrations.RunPython.noop)]
