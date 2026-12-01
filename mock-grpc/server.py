"""Minimal gRPC service with server reflection, for ContextForge gRPC → MCP.

Exposes a single Greeter.SayHello(name) → greeting service over :50051.
Reflection is enabled so ContextForge can discover the service without a .proto.
"""
from __future__ import annotations

import time
from concurrent import futures

import grpc
from grpc_reflection.v1alpha import reflection
from grpc_tools import protoc

PROTO = """
syntax = "proto3";
package greet;
service Greeter { rpc SayHello (HelloReq) returns (HelloResp); }
message HelloReq  { string name = 1; }
message HelloResp { string greeting = 1; }
"""


def _build_from_proto():
    import os, sys, tempfile
    d = tempfile.mkdtemp()
    with open(f"{d}/greet.proto", "w") as f:
        f.write(PROTO)
    protoc.main((
        "", f"-I{d}", f"--python_out={d}", f"--grpc_python_out={d}", f"{d}/greet.proto",
    ))
    sys.path.insert(0, d)
    import greet_pb2, greet_pb2_grpc  # type: ignore
    return greet_pb2, greet_pb2_grpc


def serve() -> None:
    greet_pb2, greet_pb2_grpc = _build_from_proto()

    class Greeter(greet_pb2_grpc.GreeterServicer):
        def SayHello(self, req, _ctx):  # noqa: N802
            return greet_pb2.HelloResp(greeting=f"hello, {req.name}")

    server = grpc.server(futures.ThreadPoolExecutor(max_workers=4))
    greet_pb2_grpc.add_GreeterServicer_to_server(Greeter(), server)
    SERVICE_NAMES = (
        greet_pb2.DESCRIPTOR.services_by_name["Greeter"].full_name,
        reflection.SERVICE_NAME,
    )
    reflection.enable_server_reflection(SERVICE_NAMES, server)
    server.add_insecure_port("[::]:50051")
    server.start()
    print("mock-grpc up on :50051 with reflection", flush=True)
    server.wait_for_termination()


if __name__ == "__main__":
    serve()
