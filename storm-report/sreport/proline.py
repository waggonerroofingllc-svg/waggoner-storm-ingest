"""ProLine access: READ-ONLY. Uses only POST /v1/find/project (a lookup; creates/changes nothing).
Keys come from the environment (PROLINE_PARTNER_KEY, PROLINE_COMPANY_KEY); nothing is written to disk but the report.

Field mapping (verified 2026-12-12 against getProject / Partner API /v1/find/project):
  MCP getProject      customFields[uniqueIdentifier == "v1-project-custom-field-3"]  displayName "Claim Number"
  MCP getProject      customFields[uniqueIdentifier == "v1-project-custom-field-2"]  displayName "Carrier"
  Partner API body[0] custom_field_3 = Claim Number, custom_field_2 = Carrier
  address             addressLine1/city/state/zip (getProject)  =  address1/city/state/zip (Partner API)
  homeowner           contacts[role == "Main contact"].contact.firstName/lastName  =  contact_fname/contact_lname
"""
import json, os, re, requests

def _clean(v):
    v = (v or "").strip()
    return re.sub(r"\s+", " ", v) or None

def find_project(project_id):
    h = {"PARTNER_KEY": os.environ["PROLINE_PARTNER_KEY"], "COMPANY_KEY": os.environ["PROLINE_COMPANY_KEY"], "Content-Type": "application/json"}
    r = requests.post("https://api.proline.app/v1/find/project", headers=h, json={"project_id": project_id}, timeout=60)
    r.raise_for_status()
    body = r.json().get("body")
    if not isinstance(body, list) or not body:
        raise RuntimeError(f"ProLine project {project_id} not found (or no access)")
    return from_partner(body[0], project_id)

CARRIERS = {"state farm": "State Farm", "statefarm": "State Farm", "allstate": "Allstate", "all state": "Allstate", "twia": "TWIA (Texas Windstorm Insurance Association)",
            "texas windstorm insurance association": "TWIA (Texas Windstorm Insurance Association)", "sagesure": "SageSure", "sage sure": "SageSure",
            "homesite": "Homesite", "usaa": "USAA", "farmers": "Farmers", "american risk": "American Risk"}
def norm_carrier(c):
    if not c: return c
    k = re.sub(r"[^a-z ]", "", c.lower()).strip()
    return CARRIERS.get(k, c)

def from_partner(x, project_id=None):
    name = " ".join(p for p in (_clean(x.get("contact_fname")), _clean(x.get("contact_lname"))) if p) or _clean(x.get("contact_display"))
    return {"project_id": project_id or x.get("project_id"), "project_number": _clean(str(x.get("project_number") or "")),
            "address1": _clean(x.get("address1")), "city": _clean(x.get("city")), "state": _clean(x.get("state")), "zip": _clean(x.get("zip")),
            "homeowner": name, "claim_number": _clean(x.get("custom_field_3")), "carrier": norm_carrier(_clean(x.get("custom_field_2"))), "carrier_raw": _clean(x.get("custom_field_2"))}

def from_json(path):
    """Offline fixture: either a Partner API body object or {address1,city,state,zip,homeowner,claim_number,carrier}."""
    x = json.load(open(path))
    if "custom_field_3" in x or "contact_fname" in x: return from_partner(x)
    return x

def one_line(p):
    zip5 = (p.get("zip") or "")
    parts = [p.get("address1"), p.get("city"), ((p.get("state") or "TX") + " " + zip5).strip()]
    return ", ".join(x for x in parts if x)
