import requests
import json
import argparse
import zipfile
import io
from pathlib import Path
scriptAgentApi = "http://127.0.0.1:8000"

parser = argparse.ArgumentParser(description="Generate a tailored resume and cover letter")
parser.add_argument("--url", default="")
parser.add_argument("--job-description", default="")
parser.add_argument("--output-dir", default="")
args = parser.parse_args()

url = args.url.strip()
jobDescription = args.job_description.strip()

if not url:
    parser.error("--url is required")
if not jobDescription:
    parser.error("--job-description is required")

script_dir = Path(__file__).resolve().parent
with open(script_dir / "personal_information.json", "r", encoding="utf-8") as f:
    personal_information = json.load(f)
with open(script_dir / "profile_data.json", "r", encoding="utf-8") as f:
    profile_data = json.load(f)
with open(script_dir / "experience_data.json", "r", encoding="utf-8") as f:
    experience_data = json.load(f)

payload = {
            "url": url,
            "jobDescription": jobDescription,
            "personal_information": personal_information,
            "profile_data": profile_data,
            "experience_data": experience_data,
        }
try:
    print(f"Sending job application data to {scriptAgentApi}/apply")
    response = requests.post(
        f"{scriptAgentApi}/apply",
        json=payload,
        timeout=300,
    )
except requests.RequestException as e:
    print(f"Script agent request failed: {e}")
    raise

def sanitize(value, default):
    return (
        str(value or default)
        .replace("|", "")
        .replace(" ", "_")
        .replace("/", "_")
        .replace("\\", "_")
    )

try:
    if response.status_code == 200:
        print("Response: ", response.status_code)
        output_root = Path(args.output_dir).resolve() if args.output_dir else script_dir
        current_dir = output_root / "Application_Current"
        current_dir.mkdir(parents=True, exist_ok=True)

        zip_bytes = io.BytesIO(response.content)
        with zipfile.ZipFile(zip_bytes) as zip_ref:
            zip_ref.extractall(current_dir)

        metadata_path = current_dir / "metadata.json"
        with open(metadata_path, "r") as f:
            metadata = json.load(f)

        print("Metadata clear")
        company_name = sanitize(metadata.get("company_name"), "UnknownCompany")
        position = sanitize(metadata.get("position"), "UnknownPosition")

        print("Company: ", company_name)
        print("Position: ", position)
        applied_dir = output_root / "Application_Applied" / company_name / position
        applied_dir.mkdir(parents=True, exist_ok=True)

        # Step 5: Extract ZIP to applied directory
        zip_bytes.seek(0)  # rewind the BytesIO object
        with zipfile.ZipFile(zip_bytes) as zip_ref:
            zip_ref.extractall(applied_dir)
        
        job_description_path = applied_dir / "job_description.txt"
        with open(job_description_path, "w", encoding="utf-8") as f:
            f.write(jobDescription)
        
        if metadata_path.exists():
            metadata_path.unlink()  # deletes metadata.json from current_dir

        applied_metadata = applied_dir / "metadata.json"
        if applied_metadata.exists():
            applied_metadata.unlink()  # deletes metadata.json from applied_dir
        
        print("Resume and Cover Letter saved successfully")


    else:
        print("API call failed:", response.status_code)
        raise SystemExit(1)
except Exception as e:
    print("Error in resumeAndCoverLetterGenerator ", e)
    raise SystemExit(1)