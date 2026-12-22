# frozen_string_literal: true

module Sketchup
  class ViewObserver; end
  class ModelObserver; end
  class ToolsObserver; end
  class ShadowInfoObserver; end
  class RenderingOptionsObserver; end
  class AppObserver; end

  class Pages
    class << self
      def observers = @observers ||= {}
      def add_frame_change_observer(observer) = observers[observer.object_id] = observer.object_id
      def remove_frame_change_observer(id) = observers.delete(id)
    end
    attr_accessor :selected_page
  end

  class << self
    attr_accessor :active_model
    def add_observer(observer) = @observer = observer
    def open(model)
      @active_model = model
      @observer.onOpenModel(model)
    end
  end
end

module UI
  class << self
    def time = @time ||= 0.0
    def timers = @timers ||= {}
    def start_timer(delay, repeat, &block)
      raise 'Repeated timer' if repeat

      @id = (@id || 0) + 1
      timers[@id] = [time + delay, block]
      @id
    end

    def stop_timer(id) = timers.delete(id)

    def advance(seconds)
      finish = time + seconds
      until timers.empty?
        id, (deadline, callback) = timers.min_by { |_, task| task.first }
        break if deadline > finish

        @time = deadline
        timers.delete(id)
        callback.call
      end
      @time = finish
    end
  end
end

require_relative '../jijeokdo/site3d/fast_view'

class SitePlanFastView::Session
  private

  def clock = UI.time
end

class Observable
  def observers = @observers ||= []
  def add_observer(observer) = !!(observers << observer)
  def remove_observer(observer) = !!observers.delete(observer)
  def fire(name, *args) = observers.dup.each { |listener| listener.public_send(name, *args) }
end

class FakeOptions < Observable
  def initialize(key, value, event)
    @values = { key => value }
    @event = event
  end

  def keys = @values.keys
  def [](key) = @values[key]

  def []=(key, value)
    @values[key] = value
    fire(@event, self, 1)
  end
end

Point = Struct.new(:x, :y, :z) do
  def distance(other) = Math.sqrt(to_a.zip(other.to_a).sum { |a, b| (a - b)**2 })
end

Camera = Struct.new(:eye, :target, :up, :perspective?, :fov, :height)

class FakeView < Observable
  attr_reader :camera
  def initialize = @camera = Camera.new(Point.new(10, 0, 0), Point.new(0, 0, 0), Point.new(0, 0, 1), true, 40, 10)
  def changed = fire(:onViewChanged, self)
end

class FakeTools < Observable
  def active_tool_id = 21022
  def switch(id) = fire(:onActiveToolChanged, self, nil, id)
end

class FakeModel < Observable
  attr_reader :active_view, :tools, :shadow_info, :rendering_options, :pages

  def initialize(shadow: true, ao: true)
    @active_view = FakeView.new
    @tools = FakeTools.new
    @pages = Sketchup::Pages.new
    @shadow_info = FakeOptions.new(SitePlanFastView::SHADOW, shadow, :onShadowInfoChanged)
    @rendering_options = FakeOptions.new(SitePlanFastView::AO, ao, :onRenderingOptionsChanged)
  end

  def valid? = true
  def modified? = false
  def effects = [shadow_info[SitePlanFastView::SHADOW], rendering_options[SitePlanFastView::AO]]
end

MF_GRAYED = 1
MF_CHECKED = 2
MF_UNCHECKED = 3

class FakeMenu
  def add_item(_label, &callback) = @callback = callback
  def set_validation_proc(_item, &status) = @status = status
  def click = @callback.call
  def status = @status.call
end

def assert(condition, label)
  raise label unless condition
end

def attach(model, enabled: true)
  Sketchup.active_model = model
  SitePlanFastView.attach(model, enabled: enabled)
end

model = FakeModel.new
session = attach(model)
view = model.active_view
view.changed
assert(UI.timers.empty?, 'Redraw triggered a timer')
view.camera.eye = Point.new(9, 0, 0)
view.changed
assert(model.effects == [true, true], 'View observer wrote settings immediately')
UI.advance(0)
assert(model.effects == [false, false], 'Wheel zoom did not lighten the display')
UI.advance(0.20)
view.camera.eye = Point.new(8, 0, 0)
view.changed
assert(UI.timers.size == 1, 'One burst created multiple outstanding timers')
UI.advance(0.12)
assert(model.effects == [false, false], 'Another camera change did not extend the burst')
UI.advance(0.3)
assert(model.effects == [true, true], 'Idle display did not restore')

model.tools.switch(10525)
view.camera.eye = Point.new(8, 1, 0)
view.camera.target = Point.new(0, 1, 0)
view.changed
UI.advance(0)
assert(session.active?, 'Pan with unchanged zoom did not trigger')
model.tools.switch(21022)
assert(model.effects == [true, true] && UI.timers.empty?, 'Leaving navigation did not restore')

session.motion!
UI.advance(0)
model.fire(:onPreSaveModel, model)
assert(model.effects == [true, true] && UI.timers.empty?, 'Saving could persist transient settings')
session.motion!
assert(UI.timers.empty?, 'Saving did not suppress redraw-driven navigation')
UI.advance(0.3)

session.motion!
UI.advance(0)
model.rendering_options[SitePlanFastView::AO] = true
model.rendering_options[SitePlanFastView::AO] = false
UI.advance(0.3)
assert(model.effects == [true, false], 'A later explicit user setting was overwritten')

session.motion!
UI.advance(0)
destination = Struct.new(:model, :valid?, :use_shadow_info?, :use_rendering_options?).new(model, true, true, false)
session.scene_changed(destination)
assert(model.effects == [false, false] && UI.timers.empty?, 'Scene-owned settings were overwritten')

other = FakeModel.new(shadow: false)
Sketchup.open(other)
assert(SitePlanFastView.session.nil? && view.observers.empty? && Sketchup::Pages.observers.empty?, 'Old model leaked observers')
menu = FakeMenu.new
current = SitePlanFastView.attach(other, enabled: false, menu: menu)
assert(other.active_view.observers.empty? && menu.status == MF_UNCHECKED, 'Opted-out model watches the view')
other.active_view.camera.eye = Point.new(8, 0, 0)
other.active_view.changed
assert(UI.timers.empty?, 'Opted-out model scheduled a change')
menu.click
assert(current.enabled? && menu.status == MF_CHECKED, 'Menu could not force navigation on')
other.active_view.camera.eye = Point.new(7, 0, 0)
other.active_view.changed
UI.advance(0)
assert(other.effects == [false, false], 'Enabled session should lower its enabled AO')
menu.click
assert(other.active_view.observers.empty? && menu.status == MF_UNCHECKED, 'Menu failed to stop watching the view')
assert(other.effects == [false, true] && UI.timers.empty?, 'Menu did not restore original effects')
SitePlanFastView.detach
assert(menu.status == MF_GRAYED, 'Menu retained a detached session')

other = FakeModel.new(shadow: false, ao: false)
current = attach(other)
def current.motion! = @motion_called = true
def current.motion_called? = !!@motion_called
other.active_view.camera.eye = Point.new(9, 0, 0)
other.active_view.changed
assert(!current.motion_called? && UI.timers.empty?, 'Disabled effects reached the motion handler')
SitePlanFastView.detach
puts 'Fast view timer and observer tests passed'
