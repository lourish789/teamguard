# teamguard

The System Flow

1. Data Input

	•	20 Lagos LGAs loaded with coordinates (name, lat, lng)
	•	Each LGA has elevation, historical flood frequency, and rainfall forecast (currently mock/placeholder data, to be replaced with live data post-hackathon)
	•	Each LGA has road segments with PCI scores (from your original road condition model)

1. Flood Risk Calculation (backend)

	•	For each LGA, the system runs it through a scoring formula combining elevation, flood history, and rainfall
	•	Output: a risk score (0-1) and a category ,LOW, MEDIUM, or HIGH

3. Road Closure Risk Calculation (backend) 	For each road segment, the system takes its PCI score (road condition) and combines it with its LGA’s flood risk score
	•	If a road is both in a high flood-risk zone AND already in poor condition, it’s flagged as “closure risk” with a plain-language reason

4. Frontend Display

	•	The map shows each LGA as a colored marker (green/yellow/red) based on flood risk
	•	Clicking a marker opens a side panel showing the risk breakdown and any flagged roads in that area
	•	A top banner highlights the current highest-risk zone

5. User Action

	•	Instead of just seeing “this area is risky,” the user (or emergency responder) sees which specific roads are likely to fail and can plan around them
