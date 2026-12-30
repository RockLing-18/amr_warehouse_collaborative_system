from setuptools import find_packages, setup

package_name = 'amr_vision'

setup(
    name=package_name,
    version='0.1.0',
    packages=find_packages(exclude=['test']),
    data_files=[
        ('share/ament_index/resource_index/packages',
            ['resource/' + package_name]),
        ('share/' + package_name, ['package.xml']),
        ('share/' + package_name + '/config', ['config/vision_params.yaml']),
        ('share/' + package_name + '/launch', ['launch/vision_pose.launch.py']),
    ],
    install_requires=['setuptools'],
    zip_safe=True,
    maintainer='RockLing',
    maintainer_email='noreply@example.com',
    description='V4 P4 pure-vision pose estimation package (amr_vision_pose).',
    license='Apache-2.0',
    tests_require=['pytest'],
    entry_points={
        'console_scripts': [
            'vision_pose_node = amr_vision.vision_pose_node:main',
        ],
    },
)
