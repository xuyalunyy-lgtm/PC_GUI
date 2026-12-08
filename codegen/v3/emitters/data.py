"""Compatibility exports for the portable data generators."""
from codegen.v3.emitters.data_bindings import emit_data_bindings_header, emit_data_bindings_source
from codegen.v3.emitters.data_compat import emit_v2_compat_adapter
from codegen.v3.emitters.data_mock import data_test_vectors, emit_mock_data_port
from codegen.v3.emitters.data_port import emit_data_port_header, emit_device_port_stub

__all__ = [
    "data_test_vectors",
    "emit_data_bindings_header",
    "emit_data_bindings_source",
    "emit_data_port_header",
    "emit_device_port_stub",
    "emit_mock_data_port",
    "emit_v2_compat_adapter",
]
