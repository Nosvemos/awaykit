"""Reading Away3D AWD files: binary AWD2 and text AWD1."""
from .model import (
    CHANNELS,
    Geometry,
    Joint,
    Material,
    Node,
    Scene,
    Skeleton,
    SkeletonClip,
    SubGeometry,
    Texture,
    VertexClip,
)
from .parser import parse, read, sniff

__all__ = ["CHANNELS", "Geometry", "Joint", "Material", "Node", "Scene", "Skeleton",
           "SkeletonClip", "SubGeometry", "Texture", "VertexClip", "parse", "read", "sniff"]
