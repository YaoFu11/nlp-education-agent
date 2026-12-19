# Evaluating NLP classifiers

## Precision and recall

For a named positive class, a true positive is a prediction of that class on an item that really belongs to it. A false positive is a prediction of that class on an item from another class. A false negative is an item of the positive class that the classifier assigned to another class. Precision is TP divided by (TP + FP). Recall is TP divided by (TP + FN). With 8 true positives, 2 false positives and 12 false negatives, precision is 8/10 and recall is 8/20. State the convention when a denominator is zero.

## F1 and averaging

The F1 score is the harmonic mean of precision and recall: 2PR/(P + R) when their sum is positive. It is also 2TP/(2TP + FP + FN). Macro F1 computes F1 for each class and gives all classes equal weight. Micro F1 first aggregates the true positive, false positive and false negative counts across classes. For single-label multiclass classification, micro F1 equals accuracy when all classes are included. Report the averaging convention and class distribution.

## Span evaluation

An entity extraction prediction can be scored by requiring both its boundary and entity type to match a reference span. Predicting “San Francisco” as an organization when the reference is a location is not an exact match. Predicting only “Francisco” also fails under exact matching. Token-level scoring can give partial credit but measures a different property. When reporting NER scores, specify the matching rule and how unmatched spans are counted.
