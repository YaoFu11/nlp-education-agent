from .util import normalize


class SemanticIndex:
    def __init__(self, texts, model, threshold):
        from sentence_transformers import SentenceTransformer

        self.vectors = {}
        self.added = []
        self.threshold = threshold
        self.added_set = set()
        encoder = SentenceTransformer(model, local_files_only=True, trust_remote_code=False)
        pairs = list(dict.fromkeys(texts))
        if pairs:
            embeddings = encoder.encode(pairs, normalize_embeddings=True, show_progress_bar=False)
            self.vectors = dict(zip(pairs, embeddings))

    def add(self, key, value):
        if key not in self.added_set:
            self.added.append((key, value))
            self.added_set.add(key)

    def match(self, value, should_compare=lambda _: True):
        if not normalize(value):
            return None
        embedding = self.vectors[value]
        for key, other in self.added:
            if should_compare(key) and float(embedding @ self.vectors[other]) >= self.threshold:
                return key
        return None
