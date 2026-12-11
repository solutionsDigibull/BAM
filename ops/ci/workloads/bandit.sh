phase tools setup_tools; phase clone clone; cd repo
phase report bash -c 'mkdir -p reports; cd server && uvx bandit==1.9.4 -c bandit.yaml -r api workers -f json -o ../reports/bandit.json --exit-zero'
phase gate bash -c 'cd server && uvx bandit==1.9.4 -c bandit.yaml -r api workers --severity-level high --confidence-level high'
