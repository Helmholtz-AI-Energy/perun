.. _configuration:

Configuration
=============

perun can be configured to fit different types of goals and workflows, either on the command line, decorator or using a configuration file. For more details on how use the options, go to the :ref:`usage` section.

The following table list the current options available, their default values, and a brief description.

Options
-------

.. csv-table::
    :header: "Category", "Name", "Default", "Description"

    "post-processing", "power_overhead", 0.0, "Estimated power consumption of non-measured hardware components in Watts. Will be added to the power draw and energy consumed of individual nodes. Defaults to 0 Watts"
    "post-processing", "pue", 1.0, "Power Usage Effectiveness: A measure of a data centers efficiency, calculated as
    PUE = Total facilitty energy / IT equipment energy. Applied to total energy of each run."
    "post-processing", "emissions_factor", 230.0, "Average carbon intensity of electricity (gCO2e/kWh). Applied to the total energy of all runs for the text report. Source: https://app.electricitymaps.com/zone/DE/72h/hourly. Default value from Germany 20.05.2025"
    "post-processing", "price_factor", 0.2678, "Power to Currency conversion factor (Currency/kWh). Calculated for each run. Source : https://www.stromauskunft.de/strompreise/. Default value from Germany (20.05.2025)"
    "post-processing", "price_unit", €, "Currency Icon"

    "monitor", "sampling_period", 0.1, "Seconds between measurements. Must be at least 0.001. The amount of collected data and the size of the output files grow in proportion to the sampling rate: the 0.1 s default records 10 times more samples than the previous 1 s default. Raise it (e.g. ``--sampling-period 1``) for long runs."
    "monitor", "include_backends", "", "Space separated list of backends to include during monitoring. If empty, all backends will be included. Cannot be used together with `exclude_backends`."
    "monitor", "exclude_backends", "", "Space separated list of backends to exclude during monitoring. If empty, all backends will be included. Cannot be used together with `include_backends`."
    "monitor", "include_sensors", "", "Space separated list of sensors to include during monitoring. Allows partial matches (for an exact match write e.g. '^CPU_FREQ_1$'). If empty, all sensors will be included. Cannot be used together with `exclude_sensors`."
    "monitor", "exclude_sensors", "", "Space separated list of sensors to exclude during monitoring. Allows partial matches (for an exact match write e.g. '^CPU_FREQ_1$'). If empty, all sensors will be included. Cannot be used together with `include_sensors`."
    "monitor", "queue_timeout", 60, "Seconds to wait for a result from the monitoring subprocess before considering it failed."

    "output", "app_name", None, "Name to identify the app. If **None**, name will be based on the file or function name."
    "output", "run_id", None, "ID of the current run. If **None**, the current date and time will be used. If **SLURM**, perun will look for the environmental variable **SLURM_JOB_ID** and use that."
    "output", "format", "text", "Output report format [text, pickle, csv, hdf5, json, bench]"
    "output", "data_out", "./perun_results", "perun output location."

    "benchmarking", "rounds", 1, "Number of times the application is run."
    "benchmarking", "warmup_rounds", 0, "Number of warmup rounds to run before starting the benchmarks."
    "benchmarking", "metrics", "runtime,energy", "Comma/space separated list of metrics to present on the text and bench reports. Unknown metrics are skipped. Applies to both the host/device table and the bench output."
    "benchmarking", "region_metrics", "runtime,power", "Comma/space separated list of metrics to present on the region report (text and bench)."
    "benchmarking", "group_by", "host", "How to group the report's host/device table. **host** shows one row per host plus an *All* row (the historical behaviour). **device** additionally breaks each host down into per-device rows (cpu, gpu, ram, ...)."
    "benchmarking", "metric_stats", "avg", "Comma/space separated list of statistics to show per metric: any of **avg**, **min**, **max**. ``min`` and ``max`` are computed directly from the raw sensor time-series and are only shown on the per-device rows (requires ``group_by = device``)."

    "benchmarking.units", "joule", "k", "Default order of magnitude to present total energy for the benchmarking report."
    "benchmarking.units", "second", "", "Default order of magnitude to present runtime information for the benchmarking report."
    "benchmarking.units", "percent", "", "Default order of magnitude to present percentages for the benchmarking report."
    "benchmarking.units", "watt", "k", "Default order of magnitude to present power draw for the benchmarking report."
    "benchmarking.units", "byte", "G", "Default order of magnitude to present number of bytes for the benchmarking report."

    "debug", "log_lvl", "WARNING", "Change logging output [DEBUG, INFO, WARNING, ERROR, CRITICAL]"
    "debug", "log_file", "", "Output logs to a file. Empty by default."
