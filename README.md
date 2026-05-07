# FastAPI Windows HTTP API Example

This project is a minimal FastAPI HTTP API intended to run on Windows.

## Requirements
- Python 3.8+
- Windows OS

## Setup
1. (Recommended) Create a virtual environment:
   ```
   python -m venv venv
   venv\Scripts\activate
   ```
2. Install dependencies:
   ```
   pip install -r requirements.txt
   ```

## Running the API
Run the following command from the project root:

```
uvicorn app.main:app --reload --host 0.0.0.0 --port 8000
```

Visit http://127.0.0.1:8000 in your browser.

## API Endpoints
- `GET /` — Returns a hello message.

---

*This project is intended for Windows environments only.*
