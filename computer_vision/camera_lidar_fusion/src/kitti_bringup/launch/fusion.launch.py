"""
Runs the detector and the fusion node on a KITTI bag: each 2D detection gets a 3D position
from the LiDAR points inside its box, shown as markers in RViz2.

    pixi run ws ros2 launch kitti_bringup fusion.launch.py bag:=bags/kitti_0000
    pixi run ws ros2 launch kitti_bringup fusion.launch.py bag:=bags/kitti_0016 use_coreml:=true \
        box_shrink:=0.7 depth_percentile:=0.6 min_points:=10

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
    Bag playback and RViz2 from kitti.launch.py, plus the fusion and detector nodes.
    """
    bag = LaunchConfiguration("bag")
    use_coreml = LaunchConfiguration("use_coreml")
    box_shrink = LaunchConfiguration("box_shrink")
    depth_percentile = LaunchConfiguration("depth_percentile")
    min_points = LaunchConfiguration("min_points")
    kitti_launch = PathJoinSubstitution(
        [FindPackageShare("kitti_bringup"), "launch", "kitti.launch.py"])
    fusion_rviz = PathJoinSubstitution(
        [FindPackageShare("kitti_bringup"), "rviz", "fusion.rviz"])

    return LaunchDescription([
        DeclareLaunchArgument("bag", description="bag folder, e.g. bags/kitti_0000"),
        DeclareLaunchArgument("use_coreml", default_value="false",
                              description="run inference through Core ML (macOS only)"),
        DeclareLaunchArgument("box_shrink", default_value="0.8",
                              description="factor that shrinks each 2D box about its center"),
        DeclareLaunchArgument("depth_percentile", default_value="0.5",
                              description="percentile of the in-box depths for the object's depth"),
        DeclareLaunchArgument("min_points", default_value="5",
                              description="min num of in-box LiDAR points needed for a depth"),
        IncludeLaunchDescription(
            PythonLaunchDescriptionSource(kitti_launch),
            launch_arguments={"bag": bag, "rviz_config": fusion_rviz}.items()),
        Node(package="detector_cpp", executable="detector_node", output="screen",
             parameters=[{"use_coreml": ParameterValue(use_coreml, value_type=bool)}]),
        Node(package="fusion_cpp", executable="fusion_node", output="screen",
             parameters=[{"box_shrink": ParameterValue(box_shrink, value_type=float),
                          "depth_percentile": ParameterValue(depth_percentile, value_type=float),
                          "min_points": ParameterValue(min_points, value_type=int)}])
    ])
