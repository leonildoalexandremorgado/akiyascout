name: Daily Akiya & Low-Cost Land Scraper

on:
  schedule:
    # Runs daily at 00:00 JST (15:00 UTC)
    - cron: '0 15 * * *'
  workflow_dispatch: # Allows you to trigger a scrape manually from the GitHub Actions tab

permissions:
  contents: write

jobs:
  scrape-and-commit:
    runs-on: ubuntu-latest

    steps:
      - name: Checkout Repository
        uses: actions/checkout@v4

      - name: Set up Python 3.11
        uses: actions/setup-python@v5
        with:
          python-version: '3.11'

      - name: Install Dependencies
        run: |
          python -m pip install --upgrade pip
          pip install beautifulsoup4 requests

      - name: Run Exhaustive Akiya Scraper
        env:
          # Optional: Add GEMINI_API_KEY in Repo Settings -> Secrets -> Actions for automated translation
          GEMINI_API_KEY: ${{ secrets.GEMINI_API_KEY }}
        run: |
          python scraper.py

      - name: Commit and Push Updated JSON Database
        run: |
          git config --local user.email "github-actions[bot]@users.noreply.github.com"
          git config --local user.name "github-actions[bot]"
          git add data/akiya_data.json
          git diff --quiet && git diff --staged --quiet || (git commit -m "chore(data): daily akiya database sync [skip ci]" && git push)