Transcribe the supplied original embedded workbook images for a downstream text audit. Preserve exact visible numbers, operators, colors, labels, and uncertainty; describe layout and visual marks with their source sheet/cell locations and source material identity. Do not infer missing values, calculate results, classify compliance, or issue audit verdicts. Return plain Markdown grouped by source location. Source locations:
{{LOCATIONS}}
Emit every `location` identifier above verbatim in the transcription, exactly once; do not merge or omit identifiers even when images share a cell anchor.
