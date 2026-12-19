"""Use Atlas's existing BGE installation in a separate Python environment."""

import json
import sys

from fastembed import TextEmbedding

model = TextEmbedding("BAAI/bge-small-en-v1.5", threads=2)
for line in sys.stdin:
    print(json.dumps([x.tolist() for x in model.embed(json.loads(line))]), flush=True)
