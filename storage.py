"""Helpers for mapping files to model_files rows and bucket object keys."""
import pathlib

WEIGHTS_EXTS = {'.pt', '.pth', '.pb', '.onnx', '.h5', '.hdf5', '.tflite', '.bin', '.safetensors'}
SCRIPT_EXTS = {'.py', '.sh'}
CONFIG_EXTS = {'.yaml', '.yml', '.json', '.toml', '.ini'}


def determine_file_info(filename):
    """Infers the file_type and file_format from a filename's extension."""
    ext = pathlib.Path(filename).suffix.lower()
    file_format = ext.lstrip('.') if ext else None

    if ext in WEIGHTS_EXTS:
        file_type = 'weights'
    elif ext in SCRIPT_EXTS:
        file_type = 'inference_script'
    elif ext in CONFIG_EXTS:
        file_type = 'config'
    else:
        file_type = 'other'

    return file_type, file_format


def build_storage_path(bucket, key):
    return f's3://{bucket}/{key}'
