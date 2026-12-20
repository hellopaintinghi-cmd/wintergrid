# One image for the API and all workers; template.yaml selects the handler. Needed because the solver and model
# libraries exceed Lambda's 250 MB limit for zip packages.
FROM public.ecr.aws/lambda/python:3.13
RUN dnf install -y libgomp && dnf clean all
COPY aws/requirements.lock ./
RUN pip install --no-cache-dir --only-binary=:all: -r requirements.lock
COPY backend/ backend/
COPY ml/ ml/
COPY optimization/ optimization/
COPY configs/ configs/
COPY data/processed/ data/processed/
# Engine inputs outside data/processed
COPY data/raw/weather_history.csv data/raw/
COPY data/synthetic/resource_demand.csv data/synthetic/
CMD ["backend.app.main.handler"]
