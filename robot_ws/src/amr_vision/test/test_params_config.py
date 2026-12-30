"""V0 单测：参数文件与代码默认值一致性、源码可编译性、接口文件存在性."""

import os
import py_compile
import sys

import yaml

from amr_vision.params import VisionParams, algorithm_default_mapping, load_params_yaml

PKG_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
REPO_ROOT = os.path.abspath(os.path.join(PKG_ROOT, '..', '..', '..'))


def test_yaml_params_match_code_defaults():
    yaml_path = os.path.join(PKG_ROOT, 'config', 'vision_params.yaml')
    loaded = load_params_yaml(yaml_path)
    default = VisionParams()
    assert loaded.hsv_colors == default.hsv_colors
    for name in algorithm_default_mapping():
        if name.startswith('hsv_'):
            continue
        assert getattr(loaded, name) == getattr(default, name), name


def test_yaml_contains_every_algorithm_key():
    yaml_path = os.path.join(PKG_ROOT, 'config', 'vision_params.yaml')
    with open(yaml_path, encoding='utf-8') as f:
        raw = yaml.safe_load(f)
    ros_params = raw['/**']['ros__parameters']
    for key in algorithm_default_mapping():
        assert key in ros_params, f'missing key in yaml: {key}'


def test_python_sources_compile():
    files = []
    for sub in ('amr_vision', 'launch', 'test'):
        folder = os.path.join(PKG_ROOT, sub)
        for fn in os.listdir(folder):
            if fn.endswith('.py'):
                files.append(os.path.join(folder, fn))
    assert files
    for path in files:
        py_compile.compile(path, doraise=True)


def test_estimate_pose_srv_registered():
    srv = os.path.join(REPO_ROOT, 'robot_ws', 'src', 'amr_interfaces', 'srv',
                       'EstimatePose.srv')
    cmake = os.path.join(REPO_ROOT, 'robot_ws', 'src', 'amr_interfaces',
                         'CMakeLists.txt')
    assert os.path.isfile(srv)
    with open(srv, encoding='utf-8') as f:
        text = f.read()
    req, _, resp = text.partition('\n---\n')
    assert 'goods_id' in req and 'hint' in req
    for field in ('success', 'reason', 'pose', 'confidence', 'inlier_count', 'method'):
        assert field in resp, field
    with open(cmake, encoding='utf-8') as f:
        assert 'srv/EstimatePose.srv' in f.read()
    assert sys.version_info >= (3, 8)
