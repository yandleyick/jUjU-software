"""Load the published FPSSynthNetv5 averaged weights."""
from pathlib import Path
from safetensors.torch import load_file
from research.v5_student_model import OWVSRStudentV5, OWVSRv5Config

def load_model(weights=Path(__file__).with_name("model.safetensors"), device="cpu"):
    model = OWVSRStudentV5(OWVSRv5Config.from_preset("archival_50m"))
    model.load_state_dict(load_file(str(weights), device="cpu"), strict=True)
    return model.eval().to(device)
