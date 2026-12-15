// ROS 2 node for A3: turns each 2D detection into a 3D position. Pairs the
// detector's boxes with the camera_info and LiDAR scan of the same frame,
// projects the scan into the image (projection.hpp), takes a robust depth for
// each box (box_depth.hpp), and back-projects the box center at that depth.
// Publishes vision_msgs/Detection3DArray, plus markers for RViz2.
#pragma once

#include <detector_cpp/latency_stats.hpp>
#include <message_filters/subscriber.hpp>
#include <message_filters/time_synchronizer.hpp>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/camera_info.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <tf2_ros/buffer.hpp>
#include <tf2_ros/transform_listener.hpp>
#include <vision_msgs/msg/detection2_d_array.hpp>
#include <vision_msgs/msg/detection3_d_array.hpp>
#include <visualization_msgs/msg/marker_array.hpp>

#include <cstddef>
#include <memory>

namespace fusion_cpp {

class FusionNode : public rclcpp::Node {
 public:
  FusionNode();

 private:
  using FrameSync = message_filters::TimeSynchronizer<vision_msgs::msg::Detection2DArray,
                                                      sensor_msgs::msg::CameraInfo,
                                                      sensor_msgs::msg::PointCloud2>;

  // Called by sync_ once it has all three messages of one frame (same stamp).
  // The detector publishes an array for every frame, even an empty one, so
  // every frame with a scan reaches this.
  void on_frame(const vision_msgs::msg::Detection2DArray::ConstSharedPtr& detections,
                const sensor_msgs::msg::CameraInfo::ConstSharedPtr& camera_info,
                const sensor_msgs::msg::PointCloud2::ConstSharedPtr& cloud);
  void log_counts();

  // As in projection_node: sync_ after the subscribers it's connected to, and
  // tf_listener_ after the buffer it writes into (destroyed first).
  message_filters::Subscriber<vision_msgs::msg::Detection2DArray> detections_sub_;
  message_filters::Subscriber<sensor_msgs::msg::CameraInfo> camera_info_sub_;
  message_filters::Subscriber<sensor_msgs::msg::PointCloud2> cloud_sub_;
  std::unique_ptr<FrameSync> sync_;
  rclcpp::Publisher<vision_msgs::msg::Detection3DArray>::SharedPtr detections_3d_pub_;
  rclcpp::Publisher<visualization_msgs::msg::MarkerArray>::SharedPtr markers_pub_;

  std::unique_ptr<tf2_ros::Buffer> tf_buffer_;
  std::shared_ptr<tf2_ros::TransformListener> tf_listener_;

  // Parameters, declared with their defaults and ranges in the constructor.
  float box_shrink_ = 0.f;        // shrink_box factor
  float depth_percentile_ = 0.f;  // robust_depth percentile
  std::size_t min_points_ = 0;    // robust_depth min_points

  std::size_t frames_ = 0;
  std::size_t boxes_ = 0;           // 2D detections seen
  std::size_t boxes_no_depth_ = 0;  // ... that had too few LiDAR points for a depth
  std::size_t logged_frames_ = 0;
  rclcpp::TimerBase::SharedPtr log_timer_;

  // callback time per stage (ms) for the 2s log
  detector_cpp::LatencyStats project_stats_;
  detector_cpp::LatencyStats boxes_stats_;
  detector_cpp::LatencyStats output_stats_;
  detector_cpp::LatencyStats total_stats_;
};

}  // namespace fusion_cpp
