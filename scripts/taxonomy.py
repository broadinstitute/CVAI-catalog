"""
Shared broad->narrow tag taxonomy for the CVAI catalog.

Structure per dimension:
    groups: ordered list of (broad_group_name, group_description)
    tags:   ordered list of (narrow_tag_name, broad_group_name, tag_description_or_None)

The BROAD groups are what the user filters by (fed to the Jinja templates).
The NARROW tags are the detailed descriptors attached to each model.

Narrow tags marked NEW in comments were introduced from the scraped model
descriptions (the scraper flagged models that "didn't fit a category perfectly").
Nothing here is invented -- every NEW tag traces to explicit text in a model
description in the verified DB.
"""

# ---------------------------------------------------------------------------
# dimension -> { "groups": [(name, desc)], "tags": [(name, group, desc)] }
# ---------------------------------------------------------------------------

TAXONOMY = {
    "modality": {
        "groups": [
            ("ECG", "Electrocardiography signals and printed/scanned ECG images"),
            ("PPG / Wearable", "Photoplethysmography and other wearable-sensor signals"),
            ("Echocardiography", "Cardiac ultrasound video"),
            ("Cardiac MRI", "Cardiac magnetic resonance imaging"),
            ("Cardiac CT & Angiography", "Cardiac CT, coronary CT/X-ray angiography and calcium-score CT"),
            ("Text & EHR", "Clinical free text and structured electronic health records"),
            ("Multimodal", "Systems that jointly consume more than one input modality"),
        ],
        "tags": [
            ("12-lead ECG",              "ECG",                       "Standard 10-second 12-lead ECG voltage signal"),
            ("Single-lead ECG",          "ECG",                       "Single-lead / reduced-lead ECG voltage signal"),
            ("12-lead ECG image",        "ECG",                       "Photograph/scan of a printed 12-lead ECG (image input, not raw signal)"),  # NEW
            ("PPG / wearable",           "PPG / Wearable",            "Wrist/finger photoplethysmography from wearables"),
            ("Echocardiography video",   "Echocardiography",          "Transthoracic echo video clips"),
            ("Cardiac MRI",              "Cardiac MRI",               "Cine and/or late-gadolinium-enhancement CMR"),
            ("CT angiography",           "Cardiac CT & Angiography",  "Contrast-enhanced cardiac / coronary CT angiography"),
            ("Non-contrast cardiac CT",  "Cardiac CT & Angiography",  "Gated/non-gated non-contrast chest/cardiac CT (e.g. calcium scoring)"),  # NEW
            ("X-ray coronary angiography","Cardiac CT & Angiography", "Invasive 2D X-ray coronary angiography"),  # NEW
            ("Clinical text",            "Text & EHR",                "Clinical notes, reports and cardiology literature"),
            ("Structured EHR",           "Text & EHR",                "Tabular/structured electronic health record data"),
            ("Multimodal",               "Multimodal",                "Combines imaging/signal with text or across modalities"),
        ],
    },

    "clinical_target": {
        "groups": [
            ("Arrhythmia", "Rhythm and conduction abnormalities"),
            ("Coronary & Ischemic Disease", "Coronary artery disease and ischemic events"),
            ("Cardiac Function & Hemodynamics", "Pump function and hemodynamic quantities"),
            ("Structural Heart & Cardiomyopathy", "Chamber structure, myocardium, valves and cardiomyopathies"),
            ("Prognosis & Aging", "Outcome, risk and biological-age estimation"),
            ("Other Conditions", "Specific disease targets outside the main groups"),
            ("General / Foundation", "General-purpose / foundation models with no single clinical target"),
        ],
        "tags": [
            ("Atrial fibrillation",                  "Arrhythmia",                          None),
            ("PVC / other arrhythmia",               "Arrhythmia",                          None),
            ("Acute myocardial infarction",          "Coronary & Ischemic Disease",         None),
            ("Coronary stenosis",                    "Coronary & Ischemic Disease",         None),
            ("LVEF estimation",                      "Cardiac Function & Hemodynamics",     "Left-ventricular ejection fraction"),
            ("Blood pressure estimation",            "Cardiac Function & Hemodynamics",     "Arterial blood-pressure waveform / SBP-DBP-MAP"),  # NEW
            ("Cardiac chamber segmentation",         "Structural Heart & Cardiomyopathy",   None),
            ("LGE scar burden",                      "Structural Heart & Cardiomyopathy",   None),
            ("Valvular disease",                     "Structural Heart & Cardiomyopathy",   None),
            ("Hypertrophic cardiomyopathy",          "Structural Heart & Cardiomyopathy",   None),
            ("Cardiac amyloidosis",                  "Structural Heart & Cardiomyopathy",   None),
            ("Structural heart disease (composite)", "Structural Heart & Cardiomyopathy",   "Composite of multiple echo-confirmed structural conditions"),
            ("Mortality",                            "Prognosis & Aging",                   None),
            ("Cardiac aging / biological age",       "Prognosis & Aging",                   "Predicted 'AI age' as a cardiovascular-risk biomarker"),  # NEW
            ("Chagas disease",                       "Other Conditions",                    None),
            ("Other / general",                      "General / Foundation",                None),
        ],
    },

    "task_type": {
        "groups": [
            ("Classification", "Assigning discrete labels (binary / multi-class / multi-label)"),
            ("Segmentation & Detection", "Dense pixel/voxel masks and object localization"),
            ("Regression", "Predicting continuous values"),
            ("Representation Learning", "Embeddings and retrieval"),
            ("Generation", "Synthesizing signals, waveforms or text"),
        ],
        "tags": [
            ("Binary classification",       "Classification",           None),
            ("Multi-class classification",  "Classification",           None),
            ("Multi-label classification",  "Classification",           None),
            ("Segmentation",                "Segmentation & Detection", None),
            ("Detection / localization",    "Segmentation & Detection", None),
            ("Regression",                  "Regression",               None),
            ("Embedding",                   "Representation Learning",  None),
            ("Retrieval",                   "Representation Learning",   None),
            ("Generation",                  "Generation",                None),
        ],
    },

    "architecture": {
        "groups": [
            ("Convolutional (CNN)", "1D/2D/3D convolutional networks"),
            ("Recurrent", "RNN / LSTM / GRU sequence models"),
            ("Transformer", "Attention-based models incl. ViT and LLMs"),
            ("Graph Neural Network", "Graph-based architectures"),
            ("Hybrid / Multi-branch", "Combinations of two or more architecture families"),
            ("Other", "Architectures outside the main families (e.g. diffusion, state-space)"),
        ],
        "tags": [
            ("CNN (1D)",             "Convolutional (CNN)",   "1D CNN over signals/time-series"),
            ("CNN (2D)",             "Convolutional (CNN)",   "2D CNN over images/frames"),
            ("CNN (3D)",             "Convolutional (CNN)",   "3D CNN over volumes/video"),
            ("RNN / LSTM / GRU",     "Recurrent",             None),
            ("Transformer",          "Transformer",           None),
            ("Vision Transformer",   "Transformer",           None),
            ("LLM",                  "Transformer",           "Large language model backbone"),
            ("Graph neural network", "Graph Neural Network",  None),
            ("Hybrid",               "Hybrid / Multi-branch", "Multi-branch / multi-family (detail in architecture_detail)"),
            ("Other",                "Other",                 "e.g. diffusion + structured-state-space models"),
        ],
    },

    "framework": {
        "groups": [
            ("PyTorch", "PyTorch models"),
            ("TensorFlow / Keras", "TensorFlow and Keras models"),
            ("JAX", "JAX models"),
            ("Other / Interop", "Interop and other frameworks (ONNX, scikit-learn, etc.)"),
        ],
        "tags": [
            ("PyTorch",      "PyTorch",            None),
            ("TensorFlow",   "TensorFlow / Keras", None),
            ("Keras",        "TensorFlow / Keras", None),
            ("JAX",          "JAX",                None),
            ("ONNX",         "Other / Interop",    None),
            ("scikit-learn", "Other / Interop",    None),
            ("Other",        "Other / Interop",    None),
        ],
    },

    "license": {
        "groups": [
            ("Permissive", "Permissive OSS licenses; commercial use allowed"),
            ("Copyleft", "Copyleft OSS licenses; share-alike obligations"),
            ("Open — Attribution", "Open Creative-Commons attribution; commercial use allowed"),
            ("Non-commercial / Research-only", "Non-commercial or research-use-only terms"),
            ("Other / Unknown", "Unclear, custom or unconfirmed licensing"),
        ],
        # (name, group, spdx_id, is_open_source, allows_commercial)
        "tags": [
            ("MIT",               "Permissive",                      "MIT",             1, 1),
            ("Apache 2.0",        "Permissive",                      "Apache-2.0",      1, 1),
            ("BSD 3-Clause",      "Permissive",                      "BSD-3-Clause",    1, 1),
            ("GPL 3.0",           "Copyleft",                        "GPL-3.0",         1, 1),
            ("CC BY 4.0",         "Open — Attribution",         "CC-BY-4.0",       1, 1),
            ("CC BY-NC 4.0",      "Non-commercial / Research-only",  "CC-BY-NC-4.0",    1, 0),
            ("CC BY-NC-ND 4.0",   "Non-commercial / Research-only",  "CC-BY-NC-ND-4.0", 1, 0),
            ("CC BY-NC-SA 4.0",   "Non-commercial / Research-only",  "CC-BY-NC-SA-4.0", 1, 0),
            ("Research use only", "Non-commercial / Research-only",  None,              0, 0),
            ("Other / unknown",   "Other / Unknown",                 None,              0, 0),
        ],
    },
}

# ---------------------------------------------------------------------------
# Per-model detailed-tag refinements, grounded in the scraped descriptions.
# For each (model_key, dimension) we OVERRIDE the flat column value with the
# listed narrow tags (a model may carry more than one narrow tag per dimension).
# Anything not listed here defaults to the model's existing flat column value.
# ---------------------------------------------------------------------------

MODEL_TAG_REFINEMENTS = {
    # --- Modality: models that operate on ECG *images* rather than raw signal
    "ecg-digitiser-krones-2024":        {"modality": ["12-lead ECG image"]},
    "ecg-image-amyloid-cardsyale-2024": {"modality": ["12-lead ECG image"]},
    "ecg-image-hcm-sangha-2025":        {"modality": ["12-lead ECG image"]},
    "ecg-image-lvsd-khunte-2023":       {"modality": ["12-lead ECG image"]},
    "ecg-image-targetai-cards-2025":    {"modality": ["12-lead ECG image"]},

    # --- Modality: CT sub-types the scraper flagged as not true CT angiography
    "ct-cac-deepcac-zeleznik-2021":     {"modality": ["Non-contrast cardiac CT"]},
    "angio-samvmnet-huang-2025":        {"modality": ["X-ray coronary angiography"]},

    # --- Clinical target: multi-target / age / BP cases stated in the text
    "ecg-ecg2af-ml4h-2025":   {"clinical_target": ["Atrial fibrillation", "Mortality"]},
    "ecg-age-lima-2021":      {"clinical_target": ["Cardiac aging / biological age", "Mortality"]},
    "echo-aging-rawlani-2025":{"clinical_target": ["Cardiac aging / biological age", "Mortality"]},
    "echo-lvh-duffy-2022":    {"clinical_target": ["Cardiac amyloidosis", "Hypertrophic cardiomyopathy"],
                               "task_type": ["Regression", "Multi-class classification"]},
    "ppg-ppg2abp-ibtehaz-2020": {"clinical_target": ["Blood pressure estimation"]},

    # --- Task type: pipelines that explicitly perform more than one task
    "echo-dynamic-ouyang-2020":  {"task_type": ["Regression", "Segmentation"]},
    "cardiac-mri-cinema-fu-2026": {"task_type": ["Segmentation", "Regression", "Detection / localization"]},
}


def dimensions():
    return list(TAXONOMY.keys())


def groups_for(dim):
    """Ordered list of (name, description) broad groups for a dimension."""
    return [(g[0], g[1]) for g in TAXONOMY[dim]["groups"]]


def tags_for(dim):
    """Ordered list of (tag_name, group_name) for a dimension."""
    return [(t[0], t[1]) for t in TAXONOMY[dim]["tags"]]


def group_of(dim, tag_name):
    for t in TAXONOMY[dim]["tags"]:
        if t[0] == tag_name:
            return t[1]
    raise KeyError(f"{dim!r} has no narrow tag {tag_name!r}")


# Map a verified-DB flat column -> taxonomy dimension
FLAT_COLUMN_TO_DIM = {
    "input_modality":          "modality",
    "primary_clinical_target": "clinical_target",
    "primary_task_type":       "task_type",
    "architecture":            "architecture",
    "framework":               "framework",
    "license":                 "license",
}
