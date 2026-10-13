FROM ordinaryexperts/aws-marketplace-patterns-devenv:2.8.6
# FROM devenv:latest

# install dependencies
RUN mkdir -p /tmp/code/cdk/onyx
COPY ./cdk/requirements.txt ./cdk/requirements-dev.txt ./cdk/setup.py /tmp/code/cdk/
RUN touch /tmp/code/cdk/README.md
WORKDIR /tmp/code/cdk
RUN pip3 install --break-system-packages -r requirements.txt -r requirements-dev.txt
RUN rm -rf /tmp/code

# install integration test dependencies (playwright 1.40 matches the browsers in the devenv image)
COPY ./test/integration/requirements.txt /tmp/test-requirements.txt
RUN pip3 install --break-system-packages -r /tmp/test-requirements.txt
RUN rm -f /tmp/test-requirements.txt
