# Classical text representation

## Bag of words and document features

A bag-of-words vector records token counts under a vocabulary fixed for the vocabulary-fitting split. It omits word order. Two documents can have identical vectors and express different meanings. Binary occurrence vectors store presence and count vectors store frequency. Sparse storage avoids explicitly storing the many zero entries. Include a consistent tokenization and casing rule when comparing vectors.

## TF-IDF and unseen documents

Term frequency measures a term within one document. Inverse document frequency downweights words appearing in many documents. One unsmoothed convention is IDF(t) = log(N / DF(t)), for term t present in at least one of N documents. A term appearing in every document has IDF zero under this convention. Alternative definitions use smoothing and offsets, so state the formula. Fit the vocabulary and document frequencies on the training documents, then reuse them for validation and test documents.

## N-grams and sparsity

An n-gram is a contiguous sequence of n tokens. A word bigram records a small amount of local order that a unigram representation omits. Character n-grams can provide evidence for inflections and spelling variants. Increasing the allowed n raises the number of possible features and leaves many combinations sparsely observed. Compare systems with the same training split, vocabulary rules and tokenizer.
