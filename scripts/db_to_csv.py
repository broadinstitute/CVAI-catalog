import sqlite3
import pandas as pd

def compile_database_to_csv(db_path="/Users/cam/Documents/Broad/CVAI-catalog/databases/cardio_catalog.db", output_csv="/Users/cam/Downloads/cardio_catalog_review2.csv"):
    """
    Compiles key information from cardio_catalog.db into a CSV for human review.
    Uses COALESCE to safely handle NULL fields during string concatenation.
    """
    conn = sqlite3.connect(db_path)
    
    # 1. Base Model Information
    query_models = """
        SELECT 
            m.model_id,
            m.name AS Model_Name,
            m.creator_org AS Creator_Organization,
            m.status AS Status,
            m.short_description AS Short_Description,
            m.description AS Description,
            COALESCE(a.name, 'Unspecified') AS Architecture,
            m.architecture_detail AS Architecture_Detail,
            COALESCE(fw.name, 'Unspecified') AS Framework,
            COALESCE(l.name, 'Unspecified') AS License,
            m.num_parameters AS Parameter_Count,
            m.code_url AS Code_URL,
            m.model_url AS Model_URL
        FROM models m
        LEFT JOIN architectures a ON m.architecture_id = a.architecture_id
        LEFT JOIN frameworks fw ON m.framework_id = fw.framework_id
        LEFT JOIN licenses l ON m.license_id = l.license_id
    """
    df_models = pd.read_sql_query(query_models, conn)

    # 2. Outputs (Task Types, Targets, and Data Types)
    # Using COALESCE to ensure NULL values don't wipe out the string concatenation
    query_outputs = """
        SELECT 
            o.model_id,
            GROUP_CONCAT(
                COALESCE(tt.name, 'Unspecified Task') || ' -> ' || 
                COALESCE(ct.name, 'Unspecified Target') || 
                ' (' || COALESCE(o.output_data_type, 'unspecified format') || 
                CASE WHEN o.unit IS NOT NULL THEN ', unit: ' || o.unit ELSE '' END || ')',
                ' | '
            ) AS Outputs_Summary
        FROM outputs o
        LEFT JOIN task_types tt ON o.task_type_id = tt.task_type_id
        LEFT JOIN clinical_targets ct ON o.clinical_target_id = ct.clinical_target_id
        GROUP BY o.model_id
    """
    df_outputs = pd.read_sql_query(query_outputs, conn)

    # 3. Modalities
    query_modalities = """
        SELECT
            mm.model_id,
            GROUP_CONCAT(COALESCE(mo.name, 'Unspecified'), ', ') AS Modalities,
            GROUP_CONCAT(DISTINCT COALESCE(mg.name, 'Unspecified')) AS Modality_Groups
        FROM model_modalities mm
        LEFT JOIN modalities mo ON mm.modality_id = mo.modality_id
        LEFT JOIN modality_groups mg ON mo.modality_group_id = mg.modality_group_id
        GROUP BY mm.model_id
    """
    df_modalities = pd.read_sql_query(query_modalities, conn)

    # 4. Paper Links & Titles
    query_papers = """
        SELECT 
            mp.model_id,
            GROUP_CONCAT(
                COALESCE(p.title, 'Untitled Paper') || 
                CASE WHEN p.url IS NOT NULL THEN ' [' || p.url || ']' ELSE '' END, 
                ' | '
            ) AS Papers
        FROM model_papers mp
        LEFT JOIN papers p ON mp.paper_id = p.paper_id
        GROUP BY mp.model_id
    """
    df_papers = pd.read_sql_query(query_papers, conn)

    # 5. Development (train + pretrain) subject counts
    # Same rule as the catalog: use how many subjects the model actually used
    # (model_datasets.n_subjects_used), falling back to the dataset's total size,
    # and count a dataset used for both pretraining and training only once.
    query_development = """
        SELECT
            model_id,
            SUM(n) AS Development_Subjects,
            COUNT(*) AS Development_Datasets,
            SUM(n IS NULL) AS Development_Datasets_Missing_N
        FROM (
            SELECT md.model_id, md.dataset_id, MAX(COALESCE(md.n_subjects_used, d.n_subjects)) AS n
            FROM model_datasets md
            JOIN datasets d ON md.dataset_id = d.dataset_id
            WHERE md.role IN ('train', 'pretrain')
            GROUP BY md.model_id, md.dataset_id
        )
        GROUP BY model_id
    """
    df_development = pd.read_sql_query(query_development, conn)

    # 6. Test links: highest validation level + test subject counts
    # A test link without its own n only falls back to the dataset's total when
    # the model didn't also develop on that dataset - otherwise it was a held-out
    # split, and the full dataset size would overstate the test set.
    # Ranking matches the catalog's "best eval level" (external > temporal > internal).
    query_testing = """
        SELECT
            model_id,
            CASE MAX(rank)
                WHEN 3 THEN 'External test'
                WHEN 2 THEN 'Temporal test'
                WHEN 1 THEN 'Internal test'
                ELSE 'Test only, setting unclassified'
            END AS Highest_Validation,
            SUM(n) AS Test_Subjects,
            SUM(CASE WHEN eval_setting = 'external' THEN n END) AS External_Test_Subjects,
            COUNT(*) AS Test_Datasets,
            SUM(eval_setting = 'external') AS External_Test_Datasets,
            SUM(n IS NULL) AS Test_Datasets_Missing_N
        FROM (
            SELECT
                md.model_id,
                md.eval_setting,
                CASE md.eval_setting WHEN 'external' THEN 3 WHEN 'temporal' THEN 2 WHEN 'internal' THEN 1 ELSE 0 END AS rank,
                CASE
                    WHEN md.n_subjects_used IS NOT NULL THEN md.n_subjects_used
                    WHEN EXISTS (
                        SELECT 1 FROM model_datasets dev
                        WHERE dev.model_id = md.model_id AND dev.dataset_id = md.dataset_id
                          AND dev.role IN ('train', 'pretrain')
                    ) THEN NULL
                    ELSE d.n_subjects
                END AS n
            FROM model_datasets md
            JOIN datasets d ON md.dataset_id = d.dataset_id
            WHERE md.role = 'test'
        )
        GROUP BY model_id
    """
    df_testing = pd.read_sql_query(query_testing, conn)

    # Merge all DataFrames on model_id
    df_final = df_models.merge(df_modalities, on='model_id', how='left')
    df_final = df_final.merge(df_outputs, on='model_id', how='left')
    df_final = df_final.merge(df_papers, on='model_id', how='left')
    df_final = df_final.merge(df_development, on='model_id', how='left')
    df_final = df_final.merge(df_testing, on='model_id', how='left')

    # Fill any remaining NaN values for models that have no records in secondary tables
    df_final['Outputs_Summary'] = df_final['Outputs_Summary'].fillna('No outputs recorded')
    df_final['Modalities'] = df_final['Modalities'].fillna('No modalities recorded')
    df_final['Modality_Groups'] = df_final['Modality_Groups'].fillna('No modalities recorded')
    df_final['Papers'] = df_final['Papers'].fillna('No paper linked')
    df_final['Highest_Validation'] = df_final['Highest_Validation'].fillna('No test dataset recorded')

    # Dataset counts are 0 when nothing is linked; subject totals stay blank when
    # unknown (blank = no count recorded, not zero subjects). Int64 keeps them
    # as whole numbers in the CSV instead of floats like '1200.0'.
    count_cols = [
        'Development_Datasets', 'Development_Datasets_Missing_N',
        'Test_Datasets', 'External_Test_Datasets', 'Test_Datasets_Missing_N',
    ]
    df_final[count_cols] = df_final[count_cols].fillna(0)
    subject_cols = ['Development_Subjects', 'Test_Subjects', 'External_Test_Subjects']
    df_final[count_cols + subject_cols] = df_final[count_cols + subject_cols].astype('Int64')

    # Reorder columns for optimal readability
    cols_order = [
        'model_id', 'Model_Name', 'Creator_Organization', 'Status', 'Modalities', 'Modality_Groups',
        'Outputs_Summary', 'Architecture', 'Architecture_Detail', 'Framework',
        'Parameter_Count', 'License',
        'Highest_Validation',
        'Development_Subjects', 'Development_Datasets', 'Development_Datasets_Missing_N',
        'Test_Subjects', 'External_Test_Subjects', 'Test_Datasets', 'External_Test_Datasets', 'Test_Datasets_Missing_N',
        'Description', 'Papers', 'Code_URL', 'Model_URL'
    ]
    df_final = df_final[cols_order]

    # Export to CSV
    df_final.to_csv(output_csv, index=False)
    print(f"Database successfully compiled and exported to '{output_csv}'")

    conn.close()


def compile_target_task_by_model_to_csv(db_path="/Users/cam/Documents/Broad/CVAI-catalog/databases/cardio_catalog.db", output_csv="/Users/cam/Downloads/clinical_target_task_type_by_model.csv"):
    """
    Exports one row per (model, clinical target, task type) combination the
    model actually targets, each with its broad group - for computing
    statistics like "how many models focus on disease X" by grouping/counting
    distinct model_id in the resulting CSV (e.g. a pivot table).

    A model with multiple outputs (e.g. segmentation + LVEF) gets one row per
    distinct target/task pair, not one row per output - so a model isn't
    double-counted for the same pair for having several outputs that share it.
    """
    conn = sqlite3.connect(db_path)

    query = """
        SELECT DISTINCT
            m.model_id,
            m.name AS Model_Name,
            m.status AS Status,
            COALESCE(ct.name, 'Unspecified') AS Clinical_Target,
            COALESCE(ctg.name, 'Unspecified') AS Clinical_Target_Group,
            COALESCE(tt.name, 'Unspecified') AS Task_Type,
            COALESCE(ttg.name, 'Unspecified') AS Task_Type_Group
        FROM outputs o
        JOIN models m ON o.model_id = m.model_id
        LEFT JOIN clinical_targets ct ON o.clinical_target_id = ct.clinical_target_id
        LEFT JOIN clinical_target_groups ctg ON ct.clinical_target_group_id = ctg.clinical_target_group_id
        LEFT JOIN task_types tt ON o.task_type_id = tt.task_type_id
        LEFT JOIN task_type_groups ttg ON tt.task_type_group_id = ttg.task_type_group_id
        ORDER BY Clinical_Target_Group ASC, Clinical_Target ASC, m.name ASC
    """
    df_final = pd.read_sql_query(query, conn)
    conn.close()

    df_final.to_csv(output_csv, index=False)
    print(f"Per-model clinical target / task type breakdown exported to '{output_csv}'")


EVAL_SETTINGS = ('internal', 'temporal', 'external')
# Signed metrics where the best value is 0, not the highest/lowest
CLOSER_TO_ZERO_METRICS = {'Mean difference (bias) vs reference'}
COMPARISON_GROUPS = {'internal': 'Development', 'temporal': 'Validation', 'external': 'Validation'}


def _load_classified_metrics(conn):
    """One row per performance metric, with the setting it was evaluated in.

    The setting comes from the best source available, recorded in
    Eval_Setting_Source:
      1. 'test link'  - the model's test link to the metric's dataset (most reliable)
      2. 'metric'     - the metric's own evaluation_kind (internal/external)
      3. 'dev dataset' - no test link, but the model trained on that dataset, so the
                         number is (at best) internal performance
    Anything else is 'unknown'. Comparison_Group then buckets internal as
    'Development' and temporal/external as 'Validation'.
    """
    df = pd.read_sql_query("""
        SELECT
            pm.metric_id,
            o.model_id,
            m.name AS Model_Name,
            m.status AS Status,
            o.output_id,
            COALESCE(ct.name, 'Unspecified') AS Clinical_Target,
            COALESCE(ctg.name, 'Unspecified') AS Clinical_Target_Group,
            COALESCE(tt.name, 'Unspecified') AS Task_Type,
            o.description AS Output_Description,
            mt.name AS Metric,
            mt.higher_is_better AS Higher_Is_Better,
            pm.value AS Value,
            pm.ci_low AS CI_Low,
            pm.ci_high AS CI_High,
            pm.subgroup AS Subgroup,
            pm.dataset_id,
            COALESCE(d.name, pm.eval_dataset_label, 'Dataset not specified') AS Eval_Dataset,
            pm.eval_dataset_label AS Eval_Dataset_Label,
            pm.evaluation_kind,
            d.n_subjects AS dataset_total_n,
            pm.notes AS Metric_Notes,
            pm.source_url AS Metric_Source_URL
        FROM performance_metrics pm
        JOIN outputs o ON pm.output_id = o.output_id
        JOIN models m ON o.model_id = m.model_id
        JOIN metric_types mt ON pm.metric_type_id = mt.metric_type_id
        LEFT JOIN datasets d ON pm.dataset_id = d.dataset_id
        LEFT JOIN clinical_targets ct ON o.clinical_target_id = ct.clinical_target_id
        LEFT JOIN clinical_target_groups ctg ON ct.clinical_target_group_id = ctg.clinical_target_group_id
        LEFT JOIN task_types tt ON o.task_type_id = tt.task_type_id
    """, conn)

    # How each model used each dataset (one row per model/dataset pair)
    links = pd.read_sql_query("""
        SELECT
            model_id,
            dataset_id,
            GROUP_CONCAT(role, ', ') AS Dataset_Roles,
            MAX(role IN ('train', 'pretrain')) AS used_for_development,
            MAX(role = 'test') AS has_test_link,
            MAX(CASE WHEN role = 'test' THEN eval_setting END) AS test_link_setting,
            MAX(CASE WHEN role = 'test' THEN n_subjects_used END) AS test_link_n
        FROM model_datasets
        GROUP BY model_id, dataset_id
    """, conn)
    df = df.merge(links, on=['model_id', 'dataset_id'], how='left')
    df['Dataset_Roles'] = df['Dataset_Roles'].fillna('not linked to model')

    def classify(row):
        if row['test_link_setting'] in EVAL_SETTINGS:
            return row['test_link_setting'], 'test link'
        if row['evaluation_kind'] in EVAL_SETTINGS:
            return row['evaluation_kind'], 'metric'
        if row['used_for_development'] == 1:
            return 'internal', 'dev dataset'
        return 'unknown', 'none'

    df[['Eval_Setting', 'Eval_Setting_Source']] = df.apply(classify, axis=1, result_type='expand')
    df['Comparison_Group'] = df['Eval_Setting'].map(COMPARISON_GROUPS).fillna('Unclassified')

    # Subjects in the evaluation set: the test link's count, else the dataset total -
    # but only when the model didn't also develop on it (a held-out split of a
    # development dataset is smaller than the whole dataset).
    df['Eval_N'] = df['test_link_n'].where(
        df['test_link_n'].notna(),
        df['dataset_total_n'].where(df['used_for_development'] != 1)
    ).astype('Int64')

    return df


def compile_performance_metrics_to_csv(db_path="/Users/cam/Documents/Broad/CVAI-catalog/databases/cardio_catalog.db", output_csv="/Users/cam/Downloads/performance_metrics_long.csv"):
    """
    Long format: one row per reported performance metric, tagged with whether
    it was measured on development data (internal test) or validation data
    (temporal / external test). Good for filtering and pivot tables, e.g.
    Model x Metric rows, Comparison_Group columns.
    """
    conn = sqlite3.connect(db_path)
    df = _load_classified_metrics(conn)
    conn.close()

    cols_order = [
        'metric_id', 'model_id', 'Model_Name', 'Status',
        'output_id', 'Clinical_Target', 'Clinical_Target_Group', 'Task_Type', 'Output_Description',
        'Metric', 'Higher_Is_Better', 'Subgroup', 'Value', 'CI_Low', 'CI_High',
        'Comparison_Group', 'Eval_Setting', 'Eval_Setting_Source',
        'dataset_id', 'Eval_Dataset', 'Dataset_Roles', 'Eval_N',
        'Metric_Notes', 'Metric_Source_URL',
    ]
    df = df[cols_order].astype({'dataset_id': 'Int64'})
    df = df.sort_values(['Model_Name', 'output_id', 'Metric', 'Subgroup', 'Comparison_Group'], na_position='first')

    df.to_csv(output_csv, index=False)
    print(f"Performance metrics ({len(df)} rows) exported to '{output_csv}'")


def compile_development_vs_validation_to_csv(db_path="/Users/cam/Documents/Broad/CVAI-catalog/databases/cardio_catalog.db", output_csv="/Users/cam/Downloads/performance_dev_vs_validation.csv"):
    """
    Paired format for the development-vs-validation comparison: one row per
    (development dataset, validation dataset) pair with the same model, output,
    metric type and subgroup. A model with an internal AUROC and AUROCs on 2
    external datasets for an output gives 2 rows.

    Performance_Change is signed so that negative = worse on validation,
    regardless of whether the metric is higher- or lower-is-better (e.g. an
    AUROC falling 0.90 -> 0.85 and an MAE rising 3.0 -> 3.5 are both negative).
    Direction comes from metric_types.higher_is_better, except for the signed
    metrics in CLOSER_TO_ZERO_METRICS (e.g. Bland-Altman bias), which are
    compared by magnitude.
    """
    conn = sqlite3.connect(db_path)
    df = _load_classified_metrics(conn)
    conn.close()

    keys = ['model_id', 'Model_Name', 'Status', 'output_id', 'Clinical_Target', 'Clinical_Target_Group',
            'Task_Type', 'Metric', 'Higher_Is_Better', 'Subgroup']
    side_cols = ['metric_id', 'Eval_Dataset', 'Eval_Setting', 'Eval_Setting_Source', 'Eval_N', 'Value', 'CI_Low', 'CI_High']

    # pandas won't match NaN keys in a merge, so stand in for "no subgroup"
    df['Subgroup'] = df['Subgroup'].fillna('(overall)')

    # Some outputs report several variants of the same metric on the same dataset
    # (e.g. different outcome definitions / labelling strategies), told apart only
    # in free-text notes - so they can't be matched variant-to-variant across
    # datasets. Collapse them to their mean per dataset (N_Values > 1 flags this;
    # see the long export for the individual values) instead of cross-pairing them.
    def collapse(group_df):
        grouped = group_df.groupby(keys + ['Eval_Dataset'], dropna=False)
        out = grouped.agg(
            Eval_Setting=('Eval_Setting', 'first'),
            Eval_Setting_Source=('Eval_Setting_Source', 'first'),
            Eval_N=('Eval_N', 'first'),
            Value=('Value', 'mean'),
            CI_Low=('CI_Low', 'first'),
            CI_High=('CI_High', 'first'),
            N_Values=('Value', 'size'),
            metric_id=('metric_id', lambda ids: ', '.join(str(i) for i in ids)),
        ).reset_index()
        # a CI only describes a single reported value, not a mean of variants
        out.loc[out['N_Values'] > 1, ['CI_Low', 'CI_High']] = None
        return out

    side_cols = side_cols + ['N_Values']
    dev = collapse(df[df['Comparison_Group'] == 'Development'])
    val = collapse(df[df['Comparison_Group'] == 'Validation'])
    dev = dev.rename(columns={c: f'Dev_{c}' for c in side_cols})
    val = val.rename(columns={c: f'Val_{c}' for c in side_cols})

    pairs = dev.merge(val, on=keys, how='inner')

    pairs['Difference'] = pairs['Val_Value'] - pairs['Dev_Value']
    direction = pairs['Higher_Is_Better'].map({1: 1, 0: -1})
    pairs['Performance_Change'] = pairs['Difference'] * direction
    # Signed metrics where closer to 0 is better can't be expressed by the 0/1
    # flag - compare their magnitudes instead (|dev| - |val|, positive = closer to 0).
    closer_to_zero = pairs['Metric'].isin(CLOSER_TO_ZERO_METRICS)
    pairs.loc[closer_to_zero, 'Performance_Change'] = pairs['Dev_Value'].abs() - pairs['Val_Value'].abs()
    pairs['Relative_Change_Pct'] = (pairs['Performance_Change'] / pairs['Dev_Value'].abs() * 100).where(pairs['Dev_Value'] != 0)
    pairs['Validation_Worse'] = pairs['Performance_Change'] < 0
    for col in ('Difference', 'Performance_Change', 'Relative_Change_Pct'):
        pairs[col] = pairs[col].round(4)

    cols_order = keys + [
        'Dev_Eval_Dataset', 'Dev_Eval_Setting', 'Dev_Eval_N', 'Dev_Value', 'Dev_CI_Low', 'Dev_CI_High', 'Dev_N_Values',
        'Val_Eval_Dataset', 'Val_Eval_Setting', 'Val_Eval_N', 'Val_Value', 'Val_CI_Low', 'Val_CI_High', 'Val_N_Values',
        'Difference', 'Performance_Change', 'Relative_Change_Pct', 'Validation_Worse',
        'Dev_Eval_Setting_Source', 'Val_Eval_Setting_Source', 'Dev_metric_id', 'Val_metric_id',
    ]
    pairs = pairs[cols_order].sort_values(['Model_Name', 'output_id', 'Metric', 'Subgroup', 'Val_Eval_Setting'])

    pairs.to_csv(output_csv, index=False)
    print(f"Development vs validation pairs ({len(pairs)} rows, {pairs['model_id'].nunique()} models) exported to '{output_csv}'")


# def compile_target_task_flat_to_csv(db_path="/Users/cam/Downloads/cardio_catalog-20260919-124836.db", output_csv="clinical_target_task_type_flat.csv"):
#     """
#     Long-format export: one row per (model, clinical target) plus, separately,
#     one row per (model, task type) - stacked into a single list rather than
#     paired together. A model with 2 clinical targets and 3 task types across
#     its outputs contributes 2 target rows and 3 task-type rows here (not the
#     2x3 combinations you'd get pairing them per output) - so filtering to
#     Category == 'Clinical Target' and counting distinct model_id per Value
#     gives accurate "how many models focus on disease X" stats untouched by
#     how many task types those same models happen to have, and vice versa.
#     """
#     conn = sqlite3.connect(db_path)

#     query_targets = """
#         SELECT DISTINCT
#             m.model_id,
#             m.name AS Model_Name,
#             m.status AS Status,
#             'Clinical Target' AS Category,
#             COALESCE(ct.name, 'Unspecified') AS Value,
#             COALESCE(ctg.name, 'Unspecified') AS Value_Group
#         FROM outputs o
#         JOIN models m ON o.model_id = m.model_id
#         LEFT JOIN clinical_targets ct ON o.clinical_target_id = ct.clinical_target_id
#         LEFT JOIN clinical_target_groups ctg ON ct.clinical_target_group_id = ctg.clinical_target_group_id
#     """
#     df_targets = pd.read_sql_query(query_targets, conn)

#     query_tasks = """
#         SELECT DISTINCT
#             m.model_id,
#             m.name AS Model_Name,
#             m.status AS Status,
#             'Task Type' AS Category,
#             COALESCE(tt.name, 'Unspecified') AS Value,
#             COALESCE(ttg.name, 'Unspecified') AS Value_Group
#         FROM outputs o
#         JOIN models m ON o.model_id = m.model_id
#         LEFT JOIN task_types tt ON o.task_type_id = tt.task_type_id
#         LEFT JOIN task_type_groups ttg ON tt.task_type_group_id = ttg.task_type_group_id
#     """
#     df_tasks = pd.read_sql_query(query_tasks, conn)

#     conn.close()

#     df_final = pd.concat([df_targets, df_tasks], ignore_index=True)
#     df_final = df_final.sort_values(['Category', 'Value_Group', 'Value', 'Model_Name'])

#     df_final.to_csv(output_csv, index=False)
#     print(f"Flat clinical target / task type list exported to '{output_csv}'")


if __name__ == "__main__":
    # compile_database_to_csv()
    compile_performance_metrics_to_csv()
    compile_development_vs_validation_to_csv()
    # compile_target_task_by_model_to_csv()
    # compile_target_task_flat_to_csv()


