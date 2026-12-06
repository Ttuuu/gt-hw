.PHONY: test eval

test:
	UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run pytest -q

eval:
	UV_CACHE_DIR=/private/tmp/guarded-harness-uv-cache uv run guarded-harness --runs-root artifacts/eval-runs eval --auto-approve --output-dir artifacts/eval-final
