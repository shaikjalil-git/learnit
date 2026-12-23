# Contributing to LearnIt

Thank you for helping keep **LearnIt** 100% free and open-source!

## Local Setup

1. Clone the repository and create a virtual environment:
   ```bash
   python -m venv .venv
   source .venv/bin/activate  # Windows: .venv\Scripts\activate
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Run the development server:
   ```bash
   PYTHONPATH=src uvicorn learnit.main:app --reload
   ```
4. Run the test suite before opening a PR:
   ```bash
   pytest -v
   ```

## Guidelines
- Keep functions small, well-typed, and single-purpose.
- Add or update tests in `tests/` for any API or course-engine changes.
- Never introduce paywalls, tracking, or locked features.
