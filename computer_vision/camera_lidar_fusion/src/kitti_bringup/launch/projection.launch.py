"""
Starts the projection node which projects LiDAR points onto the
image to show depth of objects in frame.

    pixi run ws ros2 launch kitti_bringup projection.launch.py bag:=bags/kitti_0000
    pixi run ws ros2 launch kitti_bringup projection.launch.py bag:=bags/kitti_0016 max_depth:=30.0

"""

from launch import LaunchDescription
from launch.actions import DeclareLaunchArgument, IncludeLaunchDescription
from launch.launch_description_sources import PythonLaunchDescriptionSource
from launch.substitutions import LaunchConfiguration, PathJoinSubstitution
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue
from launch_ros.substitutions import FindPackageShare


def generate_launch_description() -> LaunchDescription:
    """
    Bag playback and RViz2 from kitti.launch.py, plus the projection node.
    """
    bag = LaunchConfiguration("bag")
    max_depth = LaunchConfiguration("max_depth")
    kitti_launch = PathJoinSubstitution(
        [FindPackageShare("kitti_bringup"), "launch", "kitti.launch.py"])
    projection_rviz = PathJoinSubstitution(
        [FindPackageShare("kitti_bringup"), "rviz", "projection.rviz"])

    return LaunchDescription([
        DeclareLaunchArgument("bag", description="bag folder, e.g. bags/kitti_0000"),
        DeclareLaunchArgument("max_depth", default_value="50.0",
                              description="meters: depth at the red end of the color scale; "
                                          "farther points are all red"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(kitti_launch),
            launch_arguments={"bag": bag, "rviz_config": projection_rviz}.items()),
        Node(package="fusion_cpp", executable="projection_node", output="screen",
             parameters=[{"max_depth": ParameterValue(max_depth, value_type=float)}])
    ])
