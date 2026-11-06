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

    # Merge all DataFrames on model_id
    df_final = df_models.merge(df_modalities, on='model_id', how='left')
    df_final = df_final.merge(df_outputs, on='model_id', how='left')
    df_final = df_final.merge(df_papers, on='model_id', how='left')

    # Fill any remaining NaN values for models that have no records in secondary tables
    df_final['Outputs_Summary'] = df_final['Outputs_Summary'].fillna('No outputs recorded')
    df_final['Modalities'] = df_final['Modalities'].fillna('No modalities recorded')
    df_final['Modality_Groups'] = df_final['Modality_Groups'].fillna('No modalities recorded')
    df_final['Papers'] = df_final['Papers'].fillna('No paper linked')

    # Reorder columns for optimal readability
    cols_order = [
        'model_id', 'Model_Name', 'Creator_Organization', 'Status', 'Modalities', 'Modality_Groups',
        'Outputs_Summary', 'Architecture', 'Architecture_Detail', 'Framework',
        'Parameter_Count', 'License', 'Description', 'Papers', 'Code_URL', 'Model_URL'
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
    compile_database_to_csv()
    # compile_target_task_by_model_to_csv()
    # compile_target_task_flat_to_csv()


