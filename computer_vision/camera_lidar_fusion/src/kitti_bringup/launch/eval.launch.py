"""
Starts its own detection and fusion nodes. Records a sequence's output for
eval/eval_localization.py. Then exits when playback ends.

    pixi run ws ros2 launch kitti_bringup eval.launch.py seq:=0000

Note: ros2 bag record won't overwrite an existing output folder so results/kitti_<seq>
      must be deleted before re-recording.
"""

from launch import LaunchDescription
from launch.actions import (
    DeclareLaunchArgument,
    EmitEvent,
    ExecuteProcess,
    RegisterEventHandler,
    TimerAction,
)
from launch.event_handlers import OnProcessExit
from launch.events import Shutdown
from launch.substitutions import LaunchConfiguration
from launch_ros.actions import Node
from launch_ros.parameter_descriptions import ParameterValue


def generate_launch_description() -> LaunchDescription:
    """
    Detector and fusion nodes, a recorder for their output, and bag playback.
    """
    seq = LaunchConfiguration("seq")
    bag = LaunchConfiguration("bag")
    out = LaunchConfiguration("out")
    use_coreml = LaunchConfiguration("use_coreml")
    box_shrink = LaunchConfiguration("box_shrink")
    depth_percentile = LaunchConfiguration("depth_percentile")
    min_points = LaunchConfiguration("min_points")
    player = ExecuteProcess(cmd=["ros2", "bag", "play", bag, "--delay", "3.0",
                             "--wait-for-all-acked", "2000"], output="screen")

    return LaunchDescription([
        DeclareLaunchArgument("bag", default_value=["bags/kitti_", seq],
                              description="bag folder, e.g. bags/kitti_0000"),
        DeclareLaunchArgument("use_coreml", default_value="false",
                              description="run inference through Core ML (macOS only)"),
        DeclareLaunchArgument("box_shrink", default_value="0.8",
                              description="factor that shrinks each 2D box about its center"),
        DeclareLaunchArgument("depth_percentile", default_value="0.5",
                              description="percentile of the in-box depths for the object's depth"),
        DeclareLaunchArgument("min_points", default_value="5",
                              description="min num of in-box LiDAR points needed for a depth"),
        DeclareLaunchArgument("seq", description="KITTI sequence, i.e. 0000"),
        DeclareLaunchArgument("out", default_value=["results/kitti_", seq],
                              description="sequence recordings output folder"),
        Node(package="detector_cpp", executable="detector_node", output="screen",
             parameters=[{"use_coreml": ParameterValue(use_coreml, value_type=bool)}]),
        Node(package="fusion_cpp", executable="fusion_node", output="screen",
             parameters=[{"box_shrink": ParameterValue(box_shrink, value_type=float),
                          "depth_percentile": ParameterValue(depth_percentile, value_type=float),
                          "min_points": ParameterValue(min_points, value_type=int)}]),
        ExecuteProcess(cmd=["ros2", "bag", "record", "-o", out,
                            "--topics", "/detector/detections", "/fusion/detections_3d"],
                       output="screen"),
        player,
        RegisterEventHandler(OnProcessExit(
            target_action=player,
            on_exit=[TimerAction(period=2.0, actions=[
                EmitEvent(event=Shutdown(reason="playback finished"))])])),
    ])
