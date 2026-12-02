// ROS 2 node around project_points (projection.hpp): takes the KITTI camera
// image, its camera_info and the LiDAR scan with the same timestamp, projects
// the scan into the image, and publishes the image with each point drawn as a
// dot colored by depth. A2's visual check of the calibration chain.
#pragma once

#include <message_filters/subscriber.hpp>
#include <message_filters/time_synchronizer.hpp>
#include <opencv2/core.hpp>
#include <rclcpp/rclcpp.hpp>
#include <sensor_msgs/msg/camera_info.hpp>
#include <sensor_msgs/msg/image.hpp>
#include <sensor_msgs/msg/point_cloud2.hpp>
#include <tf2_ros/buffer.hpp>
#include <tf2_ros/transform_listener.hpp>

#include <memory>

namespace fusion_cpp {

class ProjectionNode : public rclcpp::Node {
 public:
  ProjectionNode();

 private:
  using FrameSync =
      message_filters::TimeSynchronizer<sensor_msgs::msg::Image, sensor_msgs::msg::CameraInfo,
                                        sensor_msgs::msg::PointCloud2>;

  // Called by sync_ once it has all three messages of one frame (same stamp).
  void on_frame(const sensor_msgs::msg::Image::ConstSharedPtr& image,
                const sensor_msgs::msg::CameraInfo::ConstSharedPtr& camera_info,
                const sensor_msgs::msg::PointCloud2::ConstSharedPtr& cloud);
  void log_frames();

  // message_filters subscribers instead of create_subscription, so the three
  // topics reach on_frame together. sync_ comes after them because members are
  // destroyed in reverse order: it disconnects before they go away.
  message_filters::Subscriber<sensor_msgs::msg::Image> image_sub_;
  message_filters::Subscriber<sensor_msgs::msg::CameraInfo> camera_info_sub_;
  message_filters::Subscriber<sensor_msgs::msg::PointCloud2> cloud_sub_;
  std::unique_ptr<FrameSync> sync_;
  rclcpp::Publisher<sensor_msgs::msg::Image>::SharedPtr overlay_pub_;

  // The listener fills the buffer from /tf_static; it holds a reference to the
  // buffer, so it's declared after it (destroyed first).
  std::unique_ptr<tf2_ros::Buffer> tf_buffer_;
  std::shared_ptr<tf2_ros::TransformListener> tf_listener_;

  double max_depth_ = 0.0;  // meters; points this far or farther get the last color
  cv::Mat depth_colors_;    // 256x1 BGR table, index 0 = nearest
  size_t frames_ = 0;
  size_t logged_frames_ = 0;
  rclcpp::TimerBase::SharedPtr log_timer_;
};

}  // namespace fusion_cpp
